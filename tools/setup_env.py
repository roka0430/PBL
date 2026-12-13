import secrets
from getpass import getpass
from pathlib import Path
from werkzeug.security import generate_password_hash

ENV_PATH = Path(".env")


def load_env():
    values = {}

    if not ENV_PATH.exists():
        return values

    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()

        if not line or line.startswith("#") or "" not in line:
            continue

        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()

    return values


def save_env(env):
    env_str = "\n".join([f"{key}={value}" for key, value in env.items()])

    if ENV_PATH.exists():
        res = input(".env already exists. Overwrite? [y/N]: ")

        if res.lower() == "y":
            ENV_PATH.write_text(env_str, encoding="utf-8")
            print(".env overwritten successfully.")
        else:
            print(".env was not changed.")
    else:
        ENV_PATH.write_text(env_str, encoding="utf-8")
        print(".env generated successfully.")


def input_password(label=""):
    while True:
        print(f"[{label}]")
        password = getpass("Input password: ")
        confirm = getpass("Confirm password: ")

        if password == confirm:
            break

        print("\033[31mPasswords do not match. Try again.\033[0m\n")

    print("")
    return password


if __name__ == "__main__":
    current_env = load_env()

    admin_password = input_password("Admin")
    viewer_password = input_password("Viewer")

    secret_key = secrets.token_hex(32)
    admin_password_hash = generate_password_hash(admin_password)
    viewer_password_hash = generate_password_hash(viewer_password)

    new_env = {
        "HARDWARE_MODE": current_env.get("HARDWARE_MODE", "mock"),
        "SECRET_KEY": secret_key,
        "ADMIN_PASSWORD_HASH": admin_password_hash,
        "VIEWER_PASSWORD_HASH": viewer_password_hash,
        "LINE_CHANNEL_ACCESS_TOKEN": current_env.get("LINE_CHANNEL_ACCESS_TOKEN", ""),
        "LINE_USER_ID": current_env.get("LINE_USER_ID", ""),
    }

    save_env(new_env)
