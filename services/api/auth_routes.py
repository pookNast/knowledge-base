"""
Authentication and authorization routes.

Provides:
- User registration
- User login
- Token refresh
- User profile
- Role management
"""

import logging
from typing import Optional
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Depends, status, Request
from pydantic import BaseModel, EmailStr

from security import (
    PasswordHasher,
    JWTHandler,
    InputValidator,
    TokenResponse,
    UserRegisterRequest,
    TokenData,
    RoleChecker,
    User,
)
from models import UserLogin, UserResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

# In-memory user store (replace with database in production)
users_db: dict = {}
sessions_db: dict = {}


class ErrorResponse(BaseModel):
    """Error response model."""
    detail: str
    error_code: str


def get_current_user(token: Optional[str] = None) -> Optional[TokenData]:
    """Extract and validate current user from token."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No authentication token provided",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return JWTHandler.verify_token(token, token_type="access")
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(e),
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(request: UserRegisterRequest):
    """Register a new user.

    Creates a new user account with email and password.
    Password is securely hashed using bcrypt.

    Args:
        request: User registration details

    Returns:
        Created user information

    Raises:
        HTTPException: If email already exists or validation fails
    """
    try:
        # Validate inputs
        email = InputValidator.sanitize_string(request.email, max_length=254)
        username = InputValidator.sanitize_string(request.username, max_length=32)

        if not InputValidator.validate_email(email):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid email format",
            )

        # Check if user exists
        if any(u["email"] == email for u in users_db.values()):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )

        if any(u["username"] == username for u in users_db.values()):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Username already taken",
            )

        # Hash password
        password_hash = PasswordHasher.hash_password(request.password)

        # Create user
        user_id = str(uuid4())
        user = {
            "user_id": user_id,
            "email": email,
            "username": username,
            "full_name": request.full_name,
            "password_hash": password_hash,
            "is_active": True,
            "roles": ["user"],
            "created_at": datetime.now(timezone.utc),
            "last_login": None,
        }

        users_db[user_id] = user

        logger.info(f"User registered: {email}")

        return UserResponse(
            user_id=user_id,
            email=email,
            username=username,
            full_name=request.full_name,
            is_active=True,
            roles=["user"],
            created_at=user["created_at"],
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Registration error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration failed",
        )


@router.post("/login", response_model=TokenResponse)
async def login(request: UserLogin, req: Request):
    """Authenticate user and issue tokens.

    Validates email and password, then issues access and refresh tokens.

    Args:
        request: Login credentials
        req: Request object for IP address

    Returns:
        Access and refresh tokens

    Raises:
        HTTPException: If credentials are invalid
    """
    try:
        email = InputValidator.sanitize_string(request.email, max_length=254)

        # Find user by email
        user = next((u for u in users_db.values() if u["email"] == email), None)

        if not user:
            logger.warning(f"Login attempt with non-existent email: {email}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        if not user["is_active"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is inactive",
            )

        # Verify password
        if not PasswordHasher.verify_password(request.password, user["password_hash"]):
            logger.warning(f"Failed login attempt for user: {email}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        # Create tokens
        access_token = JWTHandler.create_token(
            subject=user["user_id"],
            token_type="access",
            roles=user["roles"],
        )

        refresh_token = JWTHandler.create_token(
            subject=user["user_id"],
            token_type="refresh",
            roles=user["roles"],
        )

        # Update last login
        user["last_login"] = datetime.now(timezone.utc)

        # Store session
        session_id = str(uuid4())
        sessions_db[session_id] = {
            "session_id": session_id,
            "user_id": user["user_id"],
            "access_token": access_token,
            "refresh_token": refresh_token,
            "created_at": datetime.now(timezone.utc),
            "ip_address": req.client.host if req.client else None,
        }

        logger.info(f"User logged in: {email}")

        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=24 * 60 * 60,  # 24 hours in seconds
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Login error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Login failed",
        )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(refresh_token: str):
    """Refresh access token using refresh token.

    Issues a new access token using a valid refresh token.

    Args:
        refresh_token: Valid refresh token

    Returns:
        New access and refresh tokens

    Raises:
        HTTPException: If refresh token is invalid
    """
    try:
        # Verify refresh token
        token_data = JWTHandler.verify_token(refresh_token, token_type="refresh")

        # Get user
        user = users_db.get(token_data.sub)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )

        # Create new tokens
        new_access_token = JWTHandler.create_token(
            subject=user["user_id"],
            token_type="access",
            roles=user["roles"],
        )

        new_refresh_token = JWTHandler.create_token(
            subject=user["user_id"],
            token_type="refresh",
            roles=user["roles"],
        )

        logger.info(f"Token refreshed for user: {user['email']}")

        return TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            expires_in=24 * 60 * 60,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Token refresh error: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )


@router.get("/me", response_model=UserResponse)
async def get_current_user_profile(token: Optional[str] = None):
    """Get current user profile.

    Returns the authenticated user's profile information.

    Args:
        token: Access token from header

    Returns:
        User profile information

    Raises:
        HTTPException: If user is not authenticated
    """
    try:
        token_data = get_current_user(token)
        user = users_db.get(token_data.sub)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        return UserResponse(
            user_id=user["user_id"],
            email=user["email"],
            username=user["username"],
            full_name=user["full_name"],
            is_active=user["is_active"],
            roles=user["roles"],
            created_at=user["created_at"],
            last_login=user["last_login"],
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Profile fetch error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch profile",
        )


@router.post("/logout")
async def logout(token: Optional[str] = None):
    """Logout user.

    Invalidates the current session and token.

    Args:
        token: Access token from header

    Returns:
        Logout confirmation

    Raises:
        HTTPException: If user is not authenticated
    """
    try:
        token_data = get_current_user(token)

        # Invalidate sessions
        for session_id, session in list(sessions_db.items()):
            if session["user_id"] == token_data.sub:
                del sessions_db[session_id]

        user = users_db.get(token_data.sub)
        logger.info(f"User logged out: {user['email'] if user else 'unknown'}")

        return {"message": "Successfully logged out"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Logout error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Logout failed",
        )
