"""Admin setup commands.

  python -m app.manage create-admin --name "Your Name" --email you@example.com --phone "+91 98765 43210"
      Asks for a password (typed hidden), creates an active admin, and moves the current single-user setup
      into that admin's space: bots.json, settings, advisor files from data/, and the MT5 account from .env
      (using the installed terminal). Originals in data/ are kept as a backup.

  python -m app.manage reset-password --email you@example.com
"""
import argparse
import getpass
import shutil
import sys
from pathlib import Path

from dotenv import dotenv_values

from app.gateway import security as sec
from app.gateway.db import Database, now_iso
from app.gateway.security import SecretBox

ROOT = Path(__file__).resolve().parents[1]
MIGRATE = ["bots.json", "app_settings.json", "recommendations.json", "skips.jsonl"]


def _data_dir(env: dict) -> Path:
    d = Path(env.get("DATA_DIR") or "data")
    return (d if d.is_absolute() else ROOT / d).resolve()


def _ask_password(email: str) -> str:
    while True:
        pw = getpass.getpass("Password (hidden): ")
        try:
            sec.check_password_strength(pw, email)
        except sec.ValidationError as e:
            print(f"  {e}")
            continue
        if getpass.getpass("Repeat password: ") != pw:
            print("  Passwords don't match")
            continue
        return pw


def create_admin(a) -> None:
    env = {k: v for k, v in dotenv_values(ROOT / ".env").items() if v is not None}
    data = _data_dir(env)
    db = Database(data / "app.db")
    name, email, phone = sec.clean_name(a.name), sec.clean_email(a.email), sec.clean_phone(a.phone)
    if db.user_by_email(email):
        sys.exit(f"{email} already exists. Use reset-password to change its password.")
    pw = _ask_password(email)
    uid = db.create_user(name, email, phone, sec.hash_password(pw), role="admin", status="active")
    db.update_user(uid, approved_at=now_iso(), approved_by=uid, telegram_chat_id=env.get("TELEGRAM_CHAT_ID", ""))
    db.audit(uid, "create_admin", uid, "manage.py")
    member = data / "members" / str(uid)
    member.mkdir(parents=True, exist_ok=True)
    moved = []
    if not a.no_migrate and db.user_count() == 1:
        for f in MIGRATE:
            if (data / f).exists() and not (member / f).exists():
                shutil.copy2(data / f, member / f)
                moved.append(f)
    login, server, mt5_pw = env.get("MT5_LOGIN", "").strip(), env.get("MT5_SERVER", "").strip(), env.get("MT5_PASSWORD", "")
    if not a.no_migrate and env.get("BROKER", "").lower() == "mt5" and login and server and mt5_pw:
        from app.gateway.terminals import find_installed_terminal
        exe = find_installed_terminal(env.get("MT5_PATH"))
        if not exe:
            print("WARNING: MT5 terminal not found; the MT5 account was not imported. Add it on the Accounts page.")
        else:
            box = SecretBox(data / "secret.key")
            aid = db.add_account(uid, f"MT5 {login}", "mt5", int(login), server, box.encrypt(mt5_pw),
                                 terminal_path=str(exe), active=True)
            print(f"Imported MT5 account {login}@{server} (installed terminal {exe}) as the active account (id {aid}).")
    db.add_account(uid, "Paper (real prices)", "paper", active=not db.active_account(uid))
    print(f"Admin {email} created (id {uid}).")
    if moved:
        print(f"Copied into data/members/{uid}/: {', '.join(moved)} (originals kept in data/).")


def reset_password(a) -> None:
    env = {k: v for k, v in dotenv_values(ROOT / ".env").items() if v is not None}
    db = Database(_data_dir(env) / "app.db")
    u = db.user_by_email(sec.clean_email(a.email))
    if not u:
        sys.exit("No such user")
    db.update_user(u["id"], password_hash=sec.hash_password(_ask_password(u["email"])))
    db.delete_user_sessions(u["id"])
    db.audit(u["id"], "password_reset_cli", u["id"], "manage.py")
    print("Password changed; all sessions signed out.")


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m app.manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-admin")
    c.add_argument("--name", required=True)
    c.add_argument("--email", required=True)
    c.add_argument("--phone", required=True)
    c.add_argument("--no-migrate", action="store_true", help="don't import the current bots / MT5 account")
    r = sub.add_parser("reset-password")
    r.add_argument("--email", required=True)
    a = p.parse_args()
    try:
        {"create-admin": create_admin, "reset-password": reset_password}[a.cmd](a)
    except sec.ValidationError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
