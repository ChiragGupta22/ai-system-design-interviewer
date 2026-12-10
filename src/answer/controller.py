
import json
from fastapi import HTTPException
from sqlalchemy.orm import Session

from src.question.models import Question
from src.answer.model import Answer
from src.interview.models import Interview
from src.User.settings import groq_client, GROQ_MODEL


def create_answer(body, db: Session, user):
    try:
        # Check whether the question exists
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

        # Verify interview ownership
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

        # Prevent duplicate answers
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

        # Get expected answer (backend only)
        expected_answer = question.expected_answer

        if not expected_answer or not expected_answer.strip():
            raise HTTPException(
                status_code=422,
                detail="Expected answer is not available"
            )

        candidate_answer = body.answer_text.strip()

        if not candidate_answer:
            raise HTTPException(
                status_code=422,
                detail="Candidate answer cannot be empty"
            )

        # Evaluate using Groq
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
- Give low marks for irrelevant or incorrect answers.
- Compare the candidate's understanding with the reference answer.
- Do not reveal or reproduce the reference answer.

Return valid JSON only, using this structure:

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
                        "question": question.question,
                        "expected_answer": expected_answer,
                        "candidate_answer": candidate_answer
                    })
                }
            ],
            temperature=0.2,
            response_format={"type": "json_object"}
        )

        # Parse Groq response
        result = json.loads(
            evaluation_response.choices[0].message.content
        )

        marks = float(result["marks"])

        if not 0 <= marks <= 10:
            raise ValueError("Invalid marks returned by evaluator")

        # Save candidate answer
        answer = Answer(
            question_id=question.id,
            user_id=user.id,
            answer_text=candidate_answer,
            marks=round(marks, 2)
        )

        db.add(answer)
        db.commit()
        db.refresh(answer)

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
        print("ANSWER ERROR:", repr(e))

        raise HTTPException(
            status_code=500,
            detail="Answer evaluation failed"
        )
