"""Current signed in-memory session handling."""


def authorize_session(token: str, signer) -> dict:
    claims = signer.verify(token)
    return {"user_id": claims["sub"], "is_admin": claims.get("role") == "admin"}


def rotate_session(token: str, signer) -> str:
    claims = signer.verify(token)
    return signer.sign({"sub": claims["sub"], "role": claims.get("role", "user")})
