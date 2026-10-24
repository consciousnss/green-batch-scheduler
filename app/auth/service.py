from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import Role, User
from app.auth.security import hash_password, verify_password
from app.core.errors import Conflict, NotFound, ValidationFailed

MIN_PASSWORD_LEN = 8


async def authenticate(session: AsyncSession, login: str, password: str) -> User | None:
    user = await session.scalar(select(User).where(User.login == login.strip()))
    ok = verify_password(user.password_hash if user else None, password)
    if user is None or not ok or not user.is_active:
        return None
    return user


async def get_user(session: AsyncSession, user_id: int) -> User | None:
    return await session.get(User, user_id)


async def list_users(session: AsyncSession) -> list[User]:
    return list(await session.scalars(select(User).order_by(User.id)))


async def create_user(session: AsyncSession, login: str, password: str, role: Role) -> User:
    login = login.strip()
    if not login or len(login) > 64:
        raise ValidationFailed("Логин должен содержать от 1 до 64 символов.")
    if len(password) < MIN_PASSWORD_LEN:
        raise ValidationFailed(f"Пароль должен быть не короче {MIN_PASSWORD_LEN} символов.")
    if await session.scalar(select(User.id).where(User.login == login)):
        raise Conflict(f"Пользователь «{login}» уже существует.")
    user = User(login=login, password_hash=hash_password(password), role=role)
    session.add(user)
    await session.flush()
    return user


async def _get_or_404(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise NotFound("Пользователь не найден.")
    return user


async def change_role(session: AsyncSession, actor_id: int, user_id: int, role: Role) -> User:
    user = await _get_or_404(session, user_id)
    if user.id == actor_id and role != user.role:
        raise Conflict("Нельзя изменить собственную роль: администратор потеряет доступ.")
    user.role = role
    await session.flush()
    return user


async def set_active(session: AsyncSession, actor_id: int, user_id: int, active: bool) -> User:
    user = await _get_or_404(session, user_id)
    if user.id == actor_id and not active:
        raise Conflict("Нельзя отключить собственную учётную запись.")
    user.is_active = active
    await session.flush()
    return user


async def get_logins(session: AsyncSession, user_ids: set[int]) -> dict[int, str]:
    """Логины по id — для журналов (другие модули не лезут в таблицу users напрямую)."""
    if not user_ids:
        return {}
    rows = await session.execute(select(User.id, User.login).where(User.id.in_(user_ids)))
    return {uid: login for uid, login in rows}
