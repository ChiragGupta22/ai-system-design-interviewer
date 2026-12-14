
import json
import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from src.question.models import Question
from src.answer.model import Answer
from src.interview.models import Interview
from src.User.settings import groq_client, GROQ_MODEL


logger = logging.getLogger(__name__)


def create_answer(body, db: Session, user):

    try:
        # 1. Check whether question exists
        question = (
            db.query(Question)
            .filter(Question.id == body.question_id)
            .first()
        )

        if not question:
            raise HTTPException(
                status_code=404,
                detail="Question not found"
            )

        # 2. Verify interview ownership
        interview = (
            db.query(Interview)
            .filter(
                Interview.id == question.interview_id,
                Interview.user_id == user.id
            )
            .first()
        )

        if not interview:
            raise HTTPException(
                status_code=403,
                detail="You cannot answer this question"
            )

        # 3. Prevent duplicate answers
        existing_answer = (
            db.query(Answer)
            .filter(
                Answer.question_id == question.id,
                Answer.user_id == user.id
            )
            .first()
        )

        if existing_answer:
            raise HTTPException(
                status_code=409,
                detail="You have already answered this question"
            )

        # 4. Get expected answer
        expected_answer = question.expected_answer

        if not expected_answer or not expected_answer.strip():
            raise HTTPException(
                status_code=422,
                detail="Expected answer is not available"
            )

        candidate_answer = (body.answer_text or "").strip()

        if len(candidate_answer) < 15:
            raise HTTPException(
                status_code=422,
                detail="Answer must contain at least 15 characters"
            )

        # 5. Evaluate using Groq
        try:
            evaluation_response = groq_client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": """
You are an expert system design interviewer.

Evaluate the candidate's answer based on technical
correctness and understanding, NOT exact wording.

Consider:

1. Technical correctness
2. Understanding of system design concepts
3. Architecture and component choices
4. Scalability and performance
5. Reliability and fault tolerance
6. Trade-offs and reasoning

Important rules:

- Accept correct explanations written in different words.
- Give partial marks for partially correct answers.
- Do not give marks just because keywords are present.
- Do not assume concepts the candidate did not explain.
- Give very low marks for irrelevant or incorrect answers.
- Give 0 marks for completely irrelevant answers.
- Compare the candidate's understanding with the reference answer.
- Do not reveal or reproduce the reference answer.
- Evaluate only what the candidate actually explained.

Return valid JSON only:

{
    "marks": 0,
    "covered_concepts": [],
    "missing_concepts": [],
    "feedback": ""
}

Marks must be between 0 and 10.
"""
                    },
                    {
                        "role": "user",
                        "content": json.dumps({
                            "question": question.question_text,
                            "expected_answer": expected_answer,
                            "candidate_answer": candidate_answer
                        })
                    }
                ],
                temperature=0.2,
                response_format={"type": "json_object"}
            )

        except Exception as e:
            logger.exception("GROQ API ERROR")

            raise HTTPException(
                status_code=502,
                detail="AI evaluation service is temporarily unavailable"
            )

        # 6. Parse Groq response
        content = evaluation_response.choices[0].message.content

        if not content:
            raise HTTPException(
                status_code=502,
                detail="AI returned an empty evaluation"
            )

        try:
            result = json.loads(content)

        except json.JSONDecodeError:
            raise HTTPException(
                status_code=502,
                detail="AI returned an invalid evaluation format"
            )

        if not isinstance(result, dict) or "marks" not in result:
            raise HTTPException(
                status_code=502,
                detail="AI evaluation is missing marks"
            )

        # 7. Validate marks
        try:
            marks = float(result["marks"])

        except (ValueError, TypeError):
            raise HTTPException(
                status_code=502,
                detail="AI returned invalid marks"
            )

        if not 0 <= marks <= 10:
            raise HTTPException(
                status_code=502,
                detail="AI returned marks outside the valid range"
            )

        # 8. Save candidate answer
        answer = Answer(
            question_id=question.id,
            user_id=user.id,
            answer_text=candidate_answer,
            marks=round(marks, 2)
        )

        db.add(answer)
        db.commit()
        db.refresh(answer)

        # 9. Return response
        return {
            "message": "Answer saved and evaluated successfully",
            "answer": {
                "id": answer.id,
                "question_id": answer.question_id,
                "user_id": answer.user_id,
                "answer_text": answer.answer_text
            },
            "evaluation": {
                "final_marks": answer.marks
            }
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception as e:
        db.rollback()
        logger.exception("ANSWER ERROR")

        raise HTTPException(
            status_code=500,
            detail=str(e)
        )
