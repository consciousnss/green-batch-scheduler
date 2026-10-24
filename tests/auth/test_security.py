from app.auth.security import hash_password, verify_password


def test_hash_is_argon2id_with_salt() -> None:
    h1, h2 = hash_password("secret-pass"), hash_password("secret-pass")
    assert h1.startswith("$argon2id$")
    assert h1 != h2


def test_verify() -> None:
    h = hash_password("secret-pass")
    assert verify_password(h, "secret-pass")
    assert not verify_password(h, "other")


def test_verify_unknown_user_is_false() -> None:
    assert not verify_password(None, "anything")
    assert not verify_password("не-хеш", "anything")
