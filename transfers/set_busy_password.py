"""Saves the password of your Busy user in your own user folder. Run: python transfers/set_busy_password.py"""
import getpass
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parent.parent)
from transfers import secrets  # noqa: E402
from transfers.busy import ONE_LINE  # noqa: E402


def main():
    password = getpass.getpass("Password of your Busy user (nothing shows while you type): ")
    if password != getpass.getpass("Type it again: "):
        sys.exit("The two did not match. Nothing was saved.")
    if not ONE_LINE.fullmatch(password):
        sys.exit("Busy can only be sent plain English letters, digits and signs, with no space at the start or end. Change the password in Busy first. Nothing was saved.")
    secrets.write("busy", {"password": password})
    print(f"Saved in {secrets.folder()}")


if __name__ == "__main__":
    main()
