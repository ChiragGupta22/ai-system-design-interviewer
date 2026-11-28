
from fastapi import Request, HTTPException, status, Depends
from sqlalchemy.orm import Session
import jwt
from jwt.exceptions import InvalidTokenError

from src.User.settings import settings
from src.User.db import get_db
from src.User.model import TaskModel


def is_authenticated(
    req: Request,
    db: Session = Depends(get_db)
):
    auth_header = req.headers.get("Authorization")

    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="You are unauthorized"
        )

    token = auth_header.split(" ", 1)[1].strip()

    try:
        data = jwt.decode(
            token,
            settings.SECRETE_KEY,
            algorithms=[settings.ALGORITHAM]
        )

        user_id = data.get("_id")

        if not isinstance(user_id, int):
            raise HTTPException(
                status_code=401,
                detail="Invalid token payload"
            )

    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token"
        )

    user = db.query(TaskModel).filter(
        TaskModel.id == user_id
    ).first()

    if not user:
        raise HTTPException(
            status_code=401,
            detail="User not found"
        )

    return user