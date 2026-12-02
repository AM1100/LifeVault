from fastapi import APIRouter, Request, Response

from app.api.v1.dependencies import runtime
from app.core.auth import CSRF_COOKIE, SESSION_COOKIE
from app.schemas.input import Login, PasswordChange
from app.schemas.output import AuthResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=AuthResponse)
def login(body: Login, request: Request, response: Response):
    auth = runtime(request).auth
    token, payload = auth.login(
        body.username,
        body.password,
        request.client.host if request.client else "unknown",
    )
    options = {
        "samesite": "lax",
        "secure": auth.config.cookie_secure,
        "max_age": auth.config.session_ttl_hours * 3600,
    }
    response.set_cookie(SESSION_COOKIE, token, httponly=True, **options)
    response.set_cookie(CSRF_COOKIE, payload["csrf_token"], **options)
    return payload


def end_session(request):
    response = Response(status_code=204)
    secure = runtime(request).auth.config.cookie_secure
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=secure)
    response.delete_cookie(CSRF_COOKIE, secure=secure)
    return response


@router.post("/logout", status_code=204)
def logout(request: Request):
    runtime(request).auth.logout(request.state.session)
    return end_session(request)


@router.get("/me", response_model=AuthResponse)
def me(request: Request):
    session = request.state.session
    return runtime(request).auth.payload(session["username"], session["csrf_token"])


@router.post("/password", status_code=204)
def password(body: PasswordChange, request: Request):
    runtime(request).auth.change_password(
        request.state.session, body.current_password, body.new_password
    )
    return end_session(request)
