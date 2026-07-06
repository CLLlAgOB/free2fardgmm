# adminapi.py
# Copyright (C) 2025 Voloskov Aleksandr Nikolaevich

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Api module for database administration via website"""

import os
import hmac
import logging
import logging.config
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from sqlite3 import IntegrityError
import uvicorn

import aiosqlite
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Body, Depends
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, Field
from passlib.context import CryptContext
from jose import JWTError, jwt


# Logging Setup
LOG_FORMAT = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'

logging.basicConfig(level=logging.INFO,
                    format=LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")

logging_config = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {
            "format": LOG_FORMAT,
            "datefmt": "%Y-%m-%d %H:%M:%S"
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "default",
            "stream": "ext://sys.stdout"
        },
    },
    "loggers": {
        "free2fa4rdg_admin_api": {
            "handlers": ["console"],
            "level": "INFO"
        }
    }
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Executes at the start of the FastAPI application, handling initial setup tasks.
    It's responsible for initializing databases, ensuring the application starts with
    the necessary database structure. The `init_db()` function sets up the primary
    database, while `init_admin_db()` prepares the administrative database. This setup
    typically involves creating required tables and structures if they don't exist, thus
    providing the essential database schema for the application to function properly
    from the start.
    """
    await init_db()
    await init_admin_db()
    yield

app = FastAPI(lifespan=lifespan)

logging.config.dictConfig(logging_config)
logger = logging.getLogger("free2fa4rdg_admin_api")

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/auth/admin", scopes={"admin": "Admin privileges"})
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

ERROR404 = "User not found"


class ResetPasswordRequest(BaseModel):
    """class Reset Password Request"""
    secret_key: str = Field(min_length=1, max_length=256)


class TokenData(BaseModel):
    """class TokenData for stored JWT"""
    username: Optional[str] = None
    scopes: List[str] = Field(default_factory=list)
    token_version: int = 0


class AdminAuth(BaseModel):
    """class Authorization for administrator"""
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=128)


class PasswordChange(BaseModel):
    """class Password Change for administrator"""
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


SECRET_KEY = os.getenv("ADMIN_SECRET_KEY")
RESET_SECRET = os.getenv("ADMIN_RESET_SECRET", "")
RESET_PASSWORD = os.getenv("RESET_PASSWORD", "false").lower() == "true"
if not SECRET_KEY:
    raise RuntimeError("ENV ADMIN_SECRET_KEY is required for JWT.")
if len(SECRET_KEY) < 32:
    logger.warning(
        "ADMIN_SECRET_KEY is shorter than 32 characters; "
        "use a generated key outside test environments."
    )
if RESET_PASSWORD and len(RESET_SECRET) < 32:
    raise RuntimeError(
        "ADMIN_RESET_SECRET must contain at least 32 characters when reset is enabled."
    )
if RESET_PASSWORD and hmac.compare_digest(SECRET_KEY, RESET_SECRET):
    raise RuntimeError("ADMIN_RESET_SECRET must differ from ADMIN_SECRET_KEY.")

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

# Model for user data

DATABASE_PATH = '/opt/db/users.db'


class UserUpdate(BaseModel):
    """Pydantic model for updating user data."""

    domain_and_username: str = Field(
        min_length=3,
        max_length=255,
        pattern=r"^[^\s\\]+\\[^\s\\]+$",
    )
    telegram_id: int
    max_id: int
    is_bypass: bool


class User(BaseModel):
    """Pydantic model for representing user data."""

    domain_and_username: str = Field(
        min_length=3,
        max_length=255,
        pattern=r"^[^\s\\]+\\[^\s\\]+$",
    )
    telegram_id: int
    max_id: int
    is_bypass: bool = False


async def generate_password_hash(password: str) -> str:
    """
    Generates a password hash using Bcrypt.

    Args:
        password (str): The plain text password to hash.

    Returns:
        str: A hashed version of the password.
    """
    return await asyncio.to_thread(pwd_context.hash, password)


def create_access_token(data: dict, scopes: List[str], token_version: int):
    """
    Create a new access token.

    Args:
        data (dict): The data to encode in the token.
        scopes (List[str]): List of scopes (permissions) for the token.

    Returns:
        str: Encoded JWT token.
    """
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + \
        timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    now = datetime.now(timezone.utc)
    to_encode.update({
        "exp": expire,
        "iat": now,
        "jti": uuid.uuid4().hex,
        "scopes": scopes,
        "ver": token_version,
    })
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


async def authenticate_user(username: str, password: str):
    """
    Authenticate a user by their username and password.

    Args:
        username (str): Username of the user to authenticate.
        password (str): Password of the user for authentication.

    Returns:
        dict or None: User object if authentication is successful; None otherwise.
    """
    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        query = (
            'SELECT username, hashed_password, must_change_password, token_version '
            'FROM admins WHERE username = ?'
        )
        async with db_connection.execute(query, (username,)) as cursor:
            admin = await cursor.fetchone()
            if admin and await verify_password(password, admin[1]):
                return {
                    "username": admin[0],
                    "must_change_password": bool(admin[2]),
                    "token_version": int(admin[3]),
                }
    return None


async def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plain password against the hashed password.

    Args:
        plain_password (str): The plain text password to verify.
        hashed_password (str): The hashed password to verify against.

    Returns:
        bool: True if the password is correct, False otherwise.
    """
    return await asyncio.to_thread(pwd_context.verify, plain_password, hashed_password)


def validate_new_password(password: str, username: str) -> None:
    """Apply the password policy and return a concrete client-facing reason."""
    if len(password) < 8:
        raise HTTPException(
            status_code=400,
            detail="New password must contain at least 8 characters",
        )

    common_passwords = {
        "12345678",
        "admin123",
        "administrator",
        "password",
        "password1",
        "qwerty123",
    }
    if password.casefold() in common_passwords:
        raise HTTPException(
            status_code=400,
            detail="New password is too common",
        )
    if username and username.casefold() in password.casefold():
        raise HTTPException(
            status_code=400,
            detail="New password must not contain the administrator username",
        )

    character_groups = (
        any(character.islower() for character in password),
        any(character.isupper() for character in password),
        any(character.isdigit() for character in password),
        any(not character.isalnum() for character in password),
    )
    if sum(character_groups) < 3:
        raise HTTPException(
            status_code=400,
            detail=(
                "New password is too weak: use at least three groups "
                "(uppercase letters, lowercase letters, digits, symbols)"
            ),
        )


async def get_db():
    """
    Asynchronous generator that establishes and manages a database connection context.

    This function opens an asynchronous connection to the database using aiosqlite and
    provides this connection for use in database operations. After the completion of
    operations, the connection is automatically closed, ensuring proper resource
    management.

    Yields:
        db_connection: A context manager providing the database connection.

    Usage example in FastAPI:
        @app.get("/items/")
        async def read_items(db_connection=Depends(get_db)):
            async with db_connection.execute("SELECT * FROM items") as cursor:
                items = await cursor.fetchall()
                return items

    This ensures efficient and safe management of database connections, especially
    in asynchronous applications.
    """
    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        yield db_connection


async def init_db():
    """
    Asynchronously initializes the database.

    This function establishes a connection to the SQLite database using aiosqlite. It
    creates the 'users' table if it doesn't already exist. The 'users' table includes
    columns for 'domain_and_username', 'telegram_id', and 'is_bypass'. The
    'domain_and_username' column is set as the primary key and is unique for each
    record. The 'is_bypass' column is a boolean value, defaulting to FALSE if not
    specified.

    The database schema is essential for storing and managing user data effectively,
    especially in applications integrating with Telegram bots or requiring user
    authentication and management.

    This function should be called when the application starts, ensuring that the
    necessary database structure is in place for the application to function correctly.
    """
    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        await db_connection.execute('''
            CREATE TABLE IF NOT EXISTS users (
                domain_and_username TEXT PRIMARY KEY UNIQUE,
                telegram_id INTEGER,
                max_id INTEGER,
                is_bypass BOOLEAN NOT NULL DEFAULT FALSE
            )
        ''')

        # Safe migration for existing DBs: add max_id column if missing
        cols = set()
        async with db_connection.execute('PRAGMA table_info(users)') as cur:
            async for row in cur:
                cols.add(str(row[1]))
        if 'max_id' not in cols:
            # SQLite appends the new column at the end. Do NOT rely on SELECT * column order.
            # DEFAULT 0 makes legacy rows deterministic (and keeps frontend logic stable).
            await db_connection.execute('ALTER TABLE users ADD COLUMN max_id INTEGER DEFAULT 0')

        # Normalize NULL -> 0 to keep old logic stable
        await db_connection.execute('UPDATE users SET telegram_id = 0 WHERE telegram_id IS NULL')
        await db_connection.execute('UPDATE users SET max_id = 0 WHERE max_id IS NULL')

        await db_connection.commit()


async def get_authenticated_user(token: str = Depends(oauth2_scheme)):
    """
    Retrieves the current authenticated user based on the provided JWT token.

    Args:
        token (str): JWT token obtained from the request header.

    Raises:
        HTTPException: If the token is not provided,
        invalid, or the user does not have 'admin' scope.

    Returns:
        TokenData: The username and scopes from the token if validation is successful.
    """
    if token is None:
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        token_scopes = payload.get("scopes", [])
        token_version = int(payload.get("ver", -1))
        token_data = TokenData(
            scopes=token_scopes,
            username=username,
            token_version=token_version,
        )
    except JWTError as jwt_error:
        raise HTTPException(
            status_code=401,
            detail="Invalid token"
        ) from jwt_error

    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        async with db_connection.execute(
            'SELECT token_version FROM admins WHERE username = ?',
            (token_data.username,),
        ) as cursor:
            admin = await cursor.fetchone()
    if admin is None or int(admin[0]) != token_data.token_version:
        raise HTTPException(status_code=401, detail="Token has been revoked")

    if not ({"admin", "password_change"} & set(token_data.scopes)):
        raise HTTPException(
            status_code=403,
            detail="Not enough permissions",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return token_data


async def get_current_user(
        token_data: TokenData = Depends(get_authenticated_user)):
    """Require a full admin token, not a bootstrap password-change token."""
    if "admin" not in token_data.scopes:
        raise HTTPException(
            status_code=403,
            detail="Administrator password must be changed first",
            headers={"WWW-Authenticate": "Bearer"}
        )

    return token_data


@app.post("/users/")
async def add_user(user: User, _: TokenData = Depends(get_current_user)):
    """
    Adds a new user to the database.

    This function receives user data, connects asynchronously to the database, and
    attempts to insert the new user's data. It handles unique constraint violations
    by raising an HTTP 400 error if a user with the same domain_and_username already exists.

    Args:
        user (User): User object containing user data for insertion.
        current_user (User): Current authenticated user (obtained through dependency).

    Raises:
        HTTPException: 400 error if a user with the same domain_and_username already exists.

    Returns:
        dict: Confirmation message upon successful addition of the user.
    """
    user.domain_and_username = user.domain_and_username.lower()
    sql_query = (
        'INSERT INTO users (domain_and_username, telegram_id, max_id, is_bypass) '
        'VALUES (?, ?, ?, ?)'
    )
    async with aiosqlite.connect(DATABASE_PATH) as db_conn:
        try:
            await db_conn.execute(sql_query,
                                  (user.domain_and_username, user.telegram_id, user.max_id, user.is_bypass))
            await db_conn.commit()
            return {"message": "User added successfully"}
        except aiosqlite.IntegrityError as integrity_error:
            raise HTTPException(
                status_code=400,
                detail="User already exists"
            ) from integrity_error


@app.get("/users/")
async def get_all_users(_: TokenData = Depends(get_current_user)):
    """
    Fetches and returns a list of all users from the database.

    This function connects to the database asynchronously and retrieves all user records.
    Access is restricted to authenticated users only.

    Args:
        current_user (User): The authenticated user, obtained via dependency injection.

    Returns:
        List[dict]: A list of dictionaries, each representing a user record.
    """
    logger.info("get_all_users")
    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        # IMPORTANT: never use SELECT * here because legacy DBs may have column order
        # (domain_and_username, telegram_id, is_bypass, max_id) due to ALTER TABLE.
        query = (
            'SELECT domain_and_username, '
            'COALESCE(telegram_id, 0) AS telegram_id, '
            'COALESCE(max_id, 0) AS max_id, '
            'COALESCE(is_bypass, 0) AS is_bypass '
            'FROM users'
        )
        async with db_connection.execute(query) as cursor:
            return await cursor.fetchall()


@app.delete("/users/{domain_and_username}")
async def delete_user(
        domain_and_username: str,
        _: TokenData = Depends(get_current_user)):
    """
    Retrieves all users from the database.

    Connects asynchronously to the database and fetches records from the 'users' table.
    Accessible only to authenticated users.

    Args:
        _ (User): The current authenticated user, via dependency injection.

    Returns:
        List: A list of user records with all fields from the 'users' table.

    Note:
    Intended for administrative use. Access should be restricted to authorized users.
    """
    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        await db_connection.execute(
            'DELETE FROM users WHERE domain_and_username = ?', (domain_and_username,))
        await db_connection.commit()
        return {"message": "User deleted successfully"}


@app.get("/verify-token")
async def verify_token(_: TokenData = Depends(get_current_user)):
    """
    Verifies the validity of the user's authentication token.

    This endpoint checks if the provided JWT token is valid. It is accessible only to
    authenticated users, as it uses the dependency `get_current_user` to validate the
    token.

    Args:
        _ (User): The authenticated user, verified by the JWT token.

    Returns:
        dict: A message confirming the token is valid.

    This endpoint is useful for frontend applications to validate user sessions.
    """
    return {"message": "Token is valid"}

# Function for user update


@app.put("/users/{username}")
async def update_user(username: str, user_update: UserUpdate = Body(...),
                      _: TokenData = Depends(get_current_user)):
    """
    Updates the specified user's information in the database.

    This endpoint allows updating user data such as domain_and_username, telegram_id, and
    is_bypass flag for a given username. It is accessible only to authenticated users.

    Args:
        username (str): The username of the user to be updated.
        user_update (UserUpdate): Object containing the updated data.
        _ (User): The authenticated user, verified by the JWT token.

    Raises:
        HTTPException: 404 error if the user is not found, 400 error for unique constraint
                       violations, and 500 error for unexpected database errors.

    Returns:
        dict: A confirmation message upon successful update of the user.
    """
    username = username.lower()
    user_update.domain_and_username = user_update.domain_and_username.lower()
    logger.info("Updating user")
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db_connection:
            # Checking user existence
            cursor = await db_connection.execute(
                'SELECT * FROM users WHERE domain_and_username = ?', (username,))
            existing_user = await cursor.fetchone()
            if not existing_user:
                raise HTTPException(status_code=404, detail=ERROR404)

            # Updating user data
            await db_connection.execute('''
                UPDATE users SET domain_and_username = ?, telegram_id = ?, max_id = ?, is_bypass = ? 
                WHERE domain_and_username = ?''',
                                        (user_update.domain_and_username,
                                         user_update.telegram_id, user_update.max_id, user_update.is_bypass, username))
            await db_connection.commit()
            return {"message": "User updated successfully"}

    except IntegrityError as error:
        if "UNIQUE constraint failed" in str(error):
            logger.error("Unique constraint error: %s", error)
            raise HTTPException(
                status_code=400, detail="User with this domain_and_username"
                "already exists") from error
        logger.error("Database integrity error: %s", error)
        raise HTTPException(
            status_code=500, detail="Database integrity error") from error

    except HTTPException:
        raise

    except Exception as error:
        logger.error("Unexpected error: %s", error)
        raise HTTPException(
            status_code=500, detail="An unexpected error occurred") from error


@app.get("/users/{username}")
async def get_user(username: str, db_connection=Depends(get_db),
                   _: TokenData = Depends(get_current_user)):
    """
    Retrieves a specific user by username from the database.

    Args:
        username (str): Username of the user to retrieve.
        db_connection: Database connection dependency.
        _ (User): Placeholder for the authenticated user. Used for authentication check.

    Returns:
        dict: A dictionary containing the user's information if found.

    Raises:
        HTTPException: 404 error if the user is not found.
    """
    # IMPORTANT: never use SELECT * because legacy DBs can have swapped column order.
    query = (
        'SELECT domain_and_username, '
        'COALESCE(telegram_id, 0) AS telegram_id, '
        'COALESCE(max_id, 0) AS max_id, '
        'COALESCE(is_bypass, 0) AS is_bypass '
        'FROM users WHERE domain_and_username = ?'
    )
    async with db_connection.execute(query, (username,)) as cursor:
        user = await cursor.fetchone()
        if user:
            return {
                "domain_and_username": user[0],
                "telegram_id": int(user[1] or 0),
                "max_id": int(user[2] or 0),
                "is_bypass": bool(user[3]),
            }
        raise HTTPException(status_code=404, detail=ERROR404)


@app.get("/health")
async def health_check():
    """
    Health check endpoint.

    This endpoint provides a simple way to check if the service is up and running.
    It's useful for monitoring and automation purposes, like in Kubernetes liveness
    and readiness probes.

    Returns:
        dict: A dictionary with the status of the service.
    """
    return {"status": "ok"}


async def init_admin_db():
    """
    Initializes the admin database.

    Creates the 'admins' table if it does not exist and adds a default admin user
    if not already present. The default admin is useful for initial setup and testing.
    """
    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        await db_connection.execute('''
            CREATE TABLE IF NOT EXISTS admins (
                username TEXT PRIMARY KEY,
                hashed_password TEXT,
                last_password_change DATETIME DEFAULT CURRENT_TIMESTAMP,
                must_change_password BOOLEAN NOT NULL DEFAULT TRUE,
                token_version INTEGER NOT NULL DEFAULT 0
            )
        ''')
        admin_columns = set()
        async with db_connection.execute('PRAGMA table_info(admins)') as cursor:
            async for row in cursor:
                admin_columns.add(str(row[1]))
        if 'must_change_password' not in admin_columns:
            await db_connection.execute(
                'ALTER TABLE admins ADD COLUMN '
                'must_change_password BOOLEAN NOT NULL DEFAULT FALSE'
            )
        if 'token_version' not in admin_columns:
            await db_connection.execute(
                'ALTER TABLE admins ADD COLUMN '
                'token_version INTEGER NOT NULL DEFAULT 0'
            )
        await db_connection.commit()

        # Check if the admin user already exists
        async with db_connection.execute(
                'SELECT username FROM admins WHERE username = ?', ('admin',)) as cursor:
            if await cursor.fetchone() is None:
                # Add a default administrator if you don't already have one
                default_admin = "admin"
                default_password_hash = await generate_password_hash("admin")
                await db_connection.execute(
                    'INSERT INTO admins '
                    '(username, hashed_password, must_change_password) '
                    'VALUES (?, ?, TRUE)',
                    (default_admin, default_password_hash))
                await db_connection.commit()
            else:
                # Upgrade existing installations safely: if the persisted
                # password is still the known bootstrap value, enforce change.
                async with db_connection.execute(
                        'SELECT hashed_password FROM admins WHERE username = ?',
                        ('admin',)) as password_cursor:
                    password_row = await password_cursor.fetchone()
                if (
                    password_row
                    and await verify_password("admin", password_row[0])
                ):
                    await db_connection.execute(
                        'UPDATE admins SET must_change_password = TRUE '
                        'WHERE username = ?',
                        ('admin',),
                    )
                    await db_connection.commit()


@app.post("/auth/admin")
async def admin_auth(auth_details: AdminAuth):
    """
    Authenticates an admin user.

    Verifies the admin's credentials and returns an access token if authentication is
    successful. The token is used for accessing protected admin endpoints.

    Args:
        auth_details (AdminAuth): Authentication details including username and password.

    Returns:
        dict: Access token and token type if authentication is successful.

    Raises:
        HTTPException: 401 error if the username or password is incorrect.
    """
    # User verification
    user = await authenticate_user(auth_details.username, auth_details.password)
    if not user:
        raise HTTPException(
            status_code=401, detail="Incorrect username or password")
    must_change_password = user["must_change_password"]
    scopes = ["password_change"] if must_change_password else ["admin"]
    access_token = create_access_token(
        data={"sub": user["username"]},
        scopes=scopes,
        token_version=user["token_version"],
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "must_change_password": must_change_password,
    }


@app.post("/change-password")
async def change_password(password_change: PasswordChange,
                          current_user: TokenData = Depends(get_authenticated_user)):
    """
    Allows the authenticated user to change their password.

    This endpoint updates the user's password after verifying the old password.
    It is accessible only to the authenticated user.

    Args:
        password_change (PasswordChange): Object containing the old and new passwords.

    Raises:
        HTTPException: 403 error if the old password is incorrect.
                       404 error if the user is not found.

    Returns:
        dict: A message indicating successful password change.
    """

    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        # Getting hashed current password from the database
        async with db_connection.execute(
            'SELECT hashed_password FROM admins WHERE username = ?',
                (current_user.username,)) as cursor:
            current_hashed_password = await cursor.fetchone()

            if current_hashed_password is None:
                raise HTTPException(status_code=404, detail=ERROR404)

            # Checking old password
            if not await asyncio.to_thread(
                pwd_context.verify, password_change.old_password, current_hashed_password[0]
            ):
                raise HTTPException(
                    status_code=403, detail="Old password is incorrect")
            if password_change.new_password == password_change.old_password:
                raise HTTPException(
                    status_code=400,
                    detail="New password must differ from the current password",
                )
            if password_change.new_password == "admin":
                raise HTTPException(
                    status_code=400,
                    detail="The bootstrap password cannot be reused",
                )
            validate_new_password(
                password_change.new_password,
                current_user.username or "",
            )

            # Password update
            new_hashed_password = await generate_password_hash(password_change.new_password)
            await db_connection.execute(
                'UPDATE admins SET hashed_password = ?, '
                'last_password_change = CURRENT_TIMESTAMP, '
                'must_change_password = FALSE, '
                'token_version = token_version + 1 '
                'WHERE username = ?',
                (new_hashed_password, current_user.username))
            await db_connection.commit()

    return {"message": "Password changed successfully"}


@app.post("/reset-password")
async def reset_password(request: ResetPasswordRequest):
    """
    Resets the password of the admin user to a default value.

    This endpoint is used to reset the admin password using a secret key. The new
    password is set to a predefined default ('admin').

    Args:
        request (ResetPasswordRequest): Request object containing the secret key.

    Raises:
        HTTPException: 403 error if password reset is not enabled.
                       401 error if the secret key is invalid.

    Returns:
        dict: A message indicating successful password reset.
    """
    secret_key = request.secret_key
    if not RESET_PASSWORD:
        raise HTTPException(
            status_code=403, detail="Password reset not enabled")

    if not hmac.compare_digest(secret_key, RESET_SECRET):
        raise HTTPException(status_code=401, detail="Invalid secret key")

    # Reset admin password to 'admin'
    new_hashed_password = await generate_password_hash("admin")
    async with aiosqlite.connect(DATABASE_PATH) as db_connection:
        await db_connection.execute(
            'UPDATE admins SET hashed_password = ?, '
            'last_password_change = CURRENT_TIMESTAMP, '
            'must_change_password = TRUE, '
            'token_version = token_version + 1 '
            'WHERE username = ?',
            (new_hashed_password, "admin"))
        await db_connection.commit()

    return {"message": "Password reset successfully"}


@app.get("/reset-password-enabled")
async def is_reset_password_enabled():
    """
    Checks if the password reset functionality is enabled.

    This endpoint provides a simple way to check if the application's password reset feature
    is enabled or disabled. It can be used by frontend applications to conditionally display
    password reset options.

    Returns:
        dict: A dictionary with a boolean value indicating if the password reset is enabled.
    """
    return {"resetPasswordEnabled": RESET_PASSWORD}


if __name__ == "__main__":
    uvicorn.run(
        app=app,
        host="0.0.0.0",
        port=8000,
        log_level="info",
        log_config=logging_config,
        ssl_keyfile="/app/certs/free2fa4rdg_admin_api.key",
        ssl_certfile="/app/certs/free2fa4rdg_admin_api.crt"
    )
