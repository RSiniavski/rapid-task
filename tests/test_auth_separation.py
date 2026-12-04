import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models, platform_models
from app.auth import get_password_hash
from app.database import Base, get_db
from app.platform_db import PlatformBase, get_platform_db
from app.routers.auth import router as board_auth_router
from app.routers.platform_admin import router as platform_auth_router


@pytest.fixture
def auth_client():
    board_engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    platform_engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(board_engine)
    PlatformBase.metadata.create_all(platform_engine)
    BoardSession = sessionmaker(bind=board_engine, autoflush=False, autocommit=False)
    PlatformSession = sessionmaker(bind=platform_engine, autoflush=False, autocommit=False)

    board_db = BoardSession()
    platform_db = PlatformSession()
    board_db.add(models.User(
        email="board@example.com", full_name="Board User",
        hashed_password=get_password_hash("board-password"), is_active=True, is_blocked=False,
    ))
    platform_db.add(platform_models.PlatformAdmin(
        username="platform-admin", display_name="Platform Admin",
        hashed_password=get_password_hash("platform-password"), is_root=True, is_active=True,
    ))
    board_db.commit()
    platform_db.commit()

    app = FastAPI()
    app.include_router(board_auth_router)
    app.include_router(platform_auth_router)

    def override_board_db():
        yield board_db

    def override_platform_db():
        yield platform_db

    app.dependency_overrides[get_db] = override_board_db
    app.dependency_overrides[get_platform_db] = override_platform_db
    with TestClient(app) as client:
        yield client

    board_db.close()
    platform_db.close()
    board_engine.dispose()
    platform_engine.dispose()


def test_board_login_form_and_protected_endpoint(auth_client):
    response = auth_client.post(
        "/api/auth/login", data={"username": "board@example.com", "password": "board-password"}
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    assert response.json()["token_type"] == "bearer"
    assert auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_platform_oauth_form_login_and_protected_endpoint(auth_client):
    response = auth_client.post(
        "/api/platform/auth/token", data={"username": "platform-admin", "password": "platform-password"}
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    assert response.json()["token_type"] == "bearer"
    assert "admin" not in response.json()
    assert auth_client.get(
        "/api/platform/auth/me", headers={"Authorization": f"Bearer {token}"}
    ).status_code == 200


def test_platform_json_login_remains_compatible(auth_client):
    response = auth_client.post(
        "/api/platform/auth/login",
        json={"username": "platform-admin", "password": "platform-password"},
    )
    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"
    assert response.json()["admin"]["username"] == "platform-admin"


def test_tokens_are_rejected_by_the_other_authentication_domain(auth_client):
    board_token = auth_client.post(
        "/api/auth/login", data={"username": "board@example.com", "password": "board-password"}
    ).json()["access_token"]
    platform_token = auth_client.post(
        "/api/platform/auth/token", data={"username": "platform-admin", "password": "platform-password"}
    ).json()["access_token"]

    assert auth_client.get(
        "/api/platform/auth/me", headers={"Authorization": f"Bearer {board_token}"}
    ).status_code == 401
    assert auth_client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {platform_token}"}
    ).status_code == 401


def test_openapi_declares_distinct_schemes_and_assigns_them_to_operations(auth_client):
    schema = auth_client.get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    assert schemes["Board User"]["flows"]["password"]["tokenUrl"] == "/api/auth/login"
    assert schemes["Platform Admin"]["flows"]["password"]["tokenUrl"] == "/api/platform/auth/token"
    assert set(schemes) >= {"Board User", "Platform Admin"}
    assert schema["paths"]["/api/auth/me"]["get"]["security"] == [{"Board User": []}]
    assert schema["paths"]["/api/platform/auth/me"]["get"]["security"] == [{"Platform Admin": []}]
    assert "/api/auth/login" in schema["paths"]
    assert "/api/platform/auth/login" in schema["paths"]
    assert "/api/platform/auth/token" in schema["paths"]
