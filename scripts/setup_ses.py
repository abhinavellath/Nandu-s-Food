#!/usr/bin/env python3
"""
Verify SES sender/recipient emails using API only (no console required).

AWS sends a verification link to each inbox — you must click it once.
Uses credentials from .env (AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import get_settings


def main() -> None:
    settings = get_settings()
    if not settings.ses_sender_email:
        print("Set SES_SENDER_EMAIL in .env first.")
        sys.exit(1)

    emails = {settings.ses_sender_email, *settings.recipient_list}
    ses = get_boto_session().client("ses", region_name=settings.aws_region)

    print(f"Region: {settings.aws_region}")
    print(f"Verifying {len(emails)} email(s)...\n")

    for email in sorted(emails):
        ses.verify_email_identity(EmailAddress=email)
        print(f"  Verification email sent to: {email}")

    attrs = ses.get_identity_verification_attributes(Identities=list(emails))
    print("\nStatus:")
    for email in sorted(emails):
        status = attrs["VerificationAttributes"].get(email, {}).get("VerificationStatus", "Pending")
        print(f"  {email}: {status}")

    print(
        "\nNext steps:"
        "\n  1. Check each inbox for an email from Amazon SES"
        "\n  2. Click the verification link in each email"
        "\n  3. Re-run this script to confirm status shows 'Success'"
        "\n  4. Then run: python scripts/run_agent.py"
        "\n\nUntil verified, the agent saves summaries to output/ automatically."
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        sys.exit(1)
