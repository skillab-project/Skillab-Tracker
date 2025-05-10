from typing import Literal
from datetime import datetime, timedelta

from django.contrib.auth.models import User
from django.http import HttpRequest
from django.conf import settings
from ninja.security import HttpBearer
import jwt


class GlobalAuth(HttpBearer):
    @staticmethod
    def generate_token(user: User):
        return jwt.encode(
            {"user_id": user.id, "exp": datetime.now() + timedelta(days=2)},
            settings.SECRET_KEY,
            algorithm="HS256",
        )

    def authenticate(self, request: HttpRequest, token: str) -> User | Literal[False]:
        try:
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
            return User.objects.filter(id=payload["user_id"]).first() or False
        except Exception as e:
            return False
