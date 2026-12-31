"""Links Zoho Books to this tool, once. Run: python transfers/zoho_login.py"""
import getpass
import re
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parent.parent)
from transfers import Refused, secrets  # noqa: E402
from transfers.zoho import SCOPES, Zoho, ask_token  # noqa: E402

STEPS = """Linking Zoho Books. This takes about three minutes and is needed only once.

1. Open https://api-console.zoho.in in your browser and log in with the account that owns your Zoho Books company.
2. Choose Get started if you see it, then Self Client, Create now, Create, OK.
3. Open the tab Client Secret. You will copy two things from there: Client ID and Client Secret.
4. Open the tab Generate Code. Paste this into Scope, all of it, as one line:

{scopes}

5. Set Time Duration to 10 minutes. Write anything in Scope Description, for example: books assistant. Choose Create.
6. If it asks, pick Zoho Books and your company, and choose Create again. Now you see a code. It works once and only for those minutes.

What this tool may do in your Zoho Books. It cannot change or delete anything there:
{reasons}

Come back here and paste the three things. Paste with a right click. Nothing shows on the screen while you paste, that is meant to be.
"""


def ask(what):
    """Asks until the text looks like a key. Ctrl+V does not paste in some Windows windows and leaves a sign that is caught here."""
    while True:
        text = getpass.getpass(f"{what}: ").strip()
        if re.fullmatch(r"[0-9A-Za-z.]{10,200}", text):
            return text
        print("That does not look right. Copy it again and paste it with a right click.")


def main():
    print(STEPS.format(scopes=",".join(f"ZohoBooks.{s}" for s in SCOPES), reasons="\n".join(f"  {s}: {why}" for s, why in SCOPES.items())))
    keys = {"client_id": ask("Client ID"), "client_secret": ask("Client Secret")}
    try:
        data = ask_token(grant_type="authorization_code", code=ask("Code"), **keys)
        if data.get("api_domain") != "https://www.zohoapis.in":
            sys.exit("This Zoho account is not on zoho.in, the Indian one. Nothing was saved.")
        if not data.get("refresh_token"):
            sys.exit("Zoho gave no lasting key. Make a new code (step 4) and run this again. Nothing was saved.")
        secrets.write("zoho", {**keys, "refresh_token": data["refresh_token"]})
        print(f"\nSaved in {secrets.folder()}. Your companies in Zoho Books:")
        for r in Zoho({"names": {}}, {})._call("organizations")["organizations"]:
            print(f"  {r['name']}: organisation id {r['organization_id']}")
        print("Type the company name and the id into Settings of this tool, exactly as shown.")
    except Refused as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
