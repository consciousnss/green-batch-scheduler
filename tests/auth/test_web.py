import pytest
from fastapi.testclient import TestClient

from app.auth.models import Role
from app.core.config import get_settings
from app.main import create_app
from tests.web.helpers import PASSWORD, csrf_from, login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def logged_in(client: TestClient, role: Role) -> TestClient:
    make_user(role.value, role)
    assert login(client, role.value) == 303
    return client


PROTECTED = ["/", "/about", "/admin/users", "/audit"]


@pytest.mark.parametrize("path", PROTECTED)
def test_anonymous_is_redirected_to_login(client: TestClient, path: str) -> None:
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_public_routes(client: TestClient) -> None:
    assert client.get("/login").status_code == 200
    assert client.get("/health").status_code == 200


def test_htmx_unauthenticated_gets_hx_redirect(client: TestClient) -> None:
    response = client.get("/audit", headers={"HX-Request": "true"})
    assert response.headers["HX-Redirect"] == "/login"


def test_login_success_and_logout(client: TestClient) -> None:
    make_user("alice", Role.OWNER)
    assert login(client, "alice") == 303
    assert client.get("/").status_code == 200
    token = csrf_from(client, "/about")
    client.post("/logout", data={"csrf_token": token})
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_wrong_password_is_generic(client: TestClient) -> None:
    make_user("alice", Role.OWNER)
    assert login(client, "alice", "wrong-password") == 401
    assert login(client, "ghost", "whatever-123") == 401
    page = client.get("/login").text
    assert "alice" not in page


def test_inactive_user_cannot_login(client: TestClient) -> None:
    make_user("off", Role.OWNER, active=False)
    assert login(client, "off") == 401


def test_login_rate_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")
    get_settings.cache_clear()
    make_user("alice", Role.OWNER)
    for _ in range(3):
        assert login(client, "alice", "wrong-password") == 401
    # после лимита блокируется даже верный пароль
    response = client.post(
        "/login",
        data={"login": "alice", "password": PASSWORD, "csrf_token": csrf_from(client)},
    )
    assert response.status_code == 429
    assert "Слишком много неудачных попыток" in response.text


def test_login_rate_limit_can_be_disabled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOGIN_RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    get_settings.cache_clear()
    make_user("alice", Role.OWNER)
    for _ in range(4):
        assert login(client, "alice", "wrong-password") == 401
    assert login(client, "alice") == 303


def test_csrf_required_for_post(client: TestClient) -> None:
    logged_in(client, Role.ADMIN)
    assert client.post("/logout").status_code == 403
    assert client.post("/logout", data={"csrf_token": "bad"}).status_code == 403
    ok = client.post("/logout", headers={"X-CSRF-Token": csrf_from(client, "/")})
    assert ok.status_code == 200  # редирект на /login принят клиентом


ALLOWED = {
    "/": set(Role),
    "/about": set(Role),
    "/admin/users": {Role.ADMIN},
    "/audit": {Role.ADMIN, Role.AUDITOR},
}


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("path", list(ALLOWED))
def test_rbac_matrix(client: TestClient, role: Role, path: str) -> None:
    logged_in(client, role)
    response = client.get(path)
    if role in ALLOWED[path]:
        assert response.status_code == 200
    else:
        assert response.status_code == 403
        assert "Недостаточно прав" in response.text


@pytest.mark.parametrize("role", [Role.OWNER, Role.PLANNER, Role.AUDITOR])
def test_non_admin_cannot_post_admin_actions(client: TestClient, role: Role) -> None:
    logged_in(client, role)
    token = csrf_from(client, "/about")
    for url, data in [
        ("/admin/users", {"login": "x", "password": PASSWORD, "role": "owner"}),
        ("/admin/users/1/role", {"role": "admin"}),
        ("/admin/users/1/active", {"active": "false"}),
    ]:
        response = client.post(url, data={**data, "csrf_token": token}, follow_redirects=False)
        assert response.status_code == 403, url


MENU = {
    Role.OWNER: {"Главная", "Об авторе"},
    Role.PLANNER: {"Главная", "Об авторе"},
    Role.AUDITOR: {"Главная", "Журналы", "Об авторе"},
    Role.ADMIN: {"Главная", "Пользователи", "Журналы", "Об авторе"},
}


@pytest.mark.parametrize("role", list(Role))
def test_menu_depends_on_role(client: TestClient, role: Role) -> None:
    logged_in(client, role)
    html = client.get("/").text
    for label in {"Главная", "Пользователи", "Журналы", "Об авторе"}:
        assert (f">{label}</a>" in html) == (label in MENU[role]), label


def test_deactivated_user_session_is_dropped(client: TestClient) -> None:
    admin_id = make_user("boss", Role.ADMIN)
    victim_id = make_user("victim", Role.OWNER)
    other = TestClient(create_app(), raise_server_exceptions=False)
    assert login(other, "victim") == 303
    assert login(client, "boss") == 303
    token = csrf_from(client, "/admin/users")
    response = client.post(
        f"/admin/users/{victim_id}/active",
        data={"active": "false", "csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 303 and admin_id != victim_id
    assert other.get("/", follow_redirects=False).status_code == 303


def test_admin_cannot_change_own_role(client: TestClient) -> None:
    admin_id = make_user("boss", Role.ADMIN)
    assert login(client, "boss") == 303
    response = client.post(
        f"/admin/users/{admin_id}/role",
        data={"role": "owner", "csrf_token": csrf_from(client, "/admin/users")},
    )
    assert response.status_code == 409


def test_invalid_form_value_is_friendly(client: TestClient) -> None:
    logged_in(client, Role.ADMIN)
    response = client.post(
        "/admin/users",
        data={
            "login": "x",
            "password": PASSWORD,
            "role": "hacker",
            "csrf_token": csrf_from(client, "/admin/users"),
        },
    )
    assert response.status_code == 422
    assert "Некорректные данные" in response.text


def test_xss_is_escaped_in_user_list(client: TestClient) -> None:
    logged_in(client, Role.ADMIN)
    make_user("<script>alert(1)</script>", Role.OWNER)
    html = client.get("/admin/users").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
