
import json

from fastapi import HTTPException
from sqlalchemy.orm import Session

from src.User.settings import groq_client, GROQ_MODEL
from src.User.model import TaskModel
from src.interview.models import Interview
from src.question.models import Question, ExpectedConcept

from src.answer.model import Answer



def generate_question(
    interview_id: int,
    db: Session,
    user: TaskModel,
    total_questions: int = 10,
    show_expected_answer: bool = False
):
    try:
        # 1. Verify interview ownership
        interview = (
            db.query(Interview)
            .filter(
                Interview.id == interview_id,
                Interview.user_id == user.id
            )
            .first()
        )

        if not interview:
            raise HTTPException(
                status_code=404,
                detail="Interview not found"
            )

        # 2. Fetch previous questions
        previous_questions = (
            db.query(Question)
            .filter(
                Question.interview_id == interview.id
            )
            .order_by(Question.id)
            .all()
        )

        if len(previous_questions) >= total_questions:
            return {
                "completed": True,
                "message": "Interview completed",
                "total_questions": len(previous_questions)
            }

        # 3. Require an answer before generating next question
        if previous_questions:
            last_question = previous_questions[-1]

            existing_answer = (
                db.query(Answer)
                .filter(
                    Answer.question_id == last_question.id,
                    Answer.user_id == user.id
                )
                .first()
            )

            if not existing_answer:
                response_data = {
                    "completed": False,
                    "question_number": len(previous_questions),
                    "total_questions": total_questions,
                    "id": last_question.id,
                    "interview_id": last_question.interview_id,
                    "question_text": last_question.question_text,
                    "message": (
                        "Answer this question before requesting "
                        "the next one"
                    )
                }

                if show_expected_answer:
                    response_data["expected_answer"] = (
                        last_question.expected_answer
                    )

                    concepts = (
                        db.query(ExpectedConcept)
                        .filter(
                            ExpectedConcept.question_id
                            == last_question.id
                        )
                        .all()
                    )

                    response_data["expected_concepts"] = [
                        item.concept for item in concepts
                    ]

                return response_data

        # 4. Previous questions for context
        previous_texts = [
            question.question_text
            for question in previous_questions
        ]

        # 5. Generate question, expected answer and concepts
        response = groq_client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {
                    "role": "system",
                    
"content": """
You are an expert adaptive system design interviewer
conducting a real-world technical interview.

Your goal is to evaluate the candidate's understanding
through an iterative and conversational interview.

Generate exactly ONE main system design question
for the specified project.

Return valid JSON:
{
  "question_text": "Interview question",
  "expected_answer": "Detailed technically correct reference answer",
  "expected_concepts": [
    "Concept 1",
    "Concept 2",
    "Concept 3",
    "Concept 4"
  ]
}

MAIN QUESTION RULES:

- Generate a realistic system design interview question
  relevant to the specified project.
- Focus on architecture, scalability, databases,
  APIs, caching, queues, reliability and trade-offs
  wherever relevant.
- Generate 4 to 6 important expected concepts.
- Expected answers must explain the architecture
  and technical reasoning, not just list technologies.
- Avoid repeating previously asked main questions.

ADAPTIVE INTERVIEW RULES:

- Act like an experienced technical interviewer,
  not a question generator.
- Treat the candidate's answer as the starting point
  for deeper technical exploration.
- If an answer is incomplete, explore the SAME topic
  through relevant follow-up questions.
- Never jump to an unrelated topic just because
  the candidate has submitted an answer.
- Identify missing technical concepts and explore
  them one at a time.
- If the candidate mentions a technology,
  ask how or why it is used when appropriate.
- If the candidate gives a vague answer,
  ask for technical clarification.
- If the candidate gives a partially correct answer,
  acknowledge what is correct and guide them
  towards the missing concepts.
- If the candidate struggles, provide a small hint
  without revealing the complete expected answer.
- If the candidate gives a technically complete answer,
  explore its trade-offs or edge cases before
  considering the topic sufficiently covered.
- Follow-up questions must logically depend on
  the candidate's previous answers.
- Never ask the same question repeatedly.
- Never ask multiple unrelated questions at once.
- Continue probing until the current topic is
  sufficiently understood.
- Once the topic is sufficiently covered,
  move naturally to the next important system
  design area.

IMPORTANT:
- Unlimited follow-up questions are allowed.
- Maintain a natural interview conversation.
- Prioritize understanding over memorization.
- Do not unnecessarily reveal expected answers.
- Do not generate follow-up questions in this response.
  This function generates only the initial main question.

Return valid JSON only.
"""

                },
                {
                    "role": "user",
                    "content": json.dumps({
                        "project_name": interview.project_name,
                        "previous_questions": previous_texts
                    })
                }
            ],
            response_format={"type": "json_object"},
            temperature=0.7
        )

        content = response.choices[0].message.content

        if not content:
            raise ValueError("Groq returned an empty response")

        result = json.loads(content)

        question_text = result.get("question_text")
        expected_answer = result.get("expected_answer")
        concepts = result.get("expected_concepts")

        if not isinstance(question_text, str) or not question_text.strip():
            raise ValueError("Invalid question text")

        if not isinstance(expected_answer, str) or not expected_answer.strip():
            raise ValueError("Invalid expected answer")

        if not isinstance(concepts, list):
            raise ValueError("Invalid expected concepts")

        concepts = list(dict.fromkeys(
            concept.strip()
            for concept in concepts
            if isinstance(concept, str) and concept.strip()
        ))

        if len(concepts) < 2:
            raise ValueError("Groq returned too few expected concepts")

        # 6. Save question first to get its ID
        question = Question(
            interview_id=interview.id,
            question_text=question_text.strip(),
            expected_answer=expected_answer.strip()
        )

        db.add(question)
        db.flush()



        # 9. Save expected concepts
        for concept in concepts:
            db.add(
                ExpectedConcept(
                    question_id=question.id,
                    concept=concept
                )
            )

        # 10. Commit all records together
        db.commit()
        db.refresh(question)

        # 11. Prepare response
        response_data = {
            "completed": False,
            "question_number": len(previous_questions) + 1,
            "total_questions": total_questions,
            "id": question.id,
            "interview_id": question.interview_id,
            "question_text": question.question_text
        }

        if show_expected_answer:
            response_data["expected_answer"] = (
                question.expected_answer
            )
            response_data["expected_concepts"] = concepts

        return response_data

    except HTTPException:
        db.rollback()
        raise

    except Exception as e:
        db.rollback()   
        print("Actual error:", repr(e),flush=True)
        raise HTTPException(
            status_code=500,
            detail="Question generation or database save failed"
        )
