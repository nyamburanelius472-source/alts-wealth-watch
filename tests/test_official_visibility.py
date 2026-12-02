"""Checks that an official can never see the verification outcome of a filing.

The verification outcomes are admin-only: the official's own screens must keep
reporting "Under verification" whether the reviewer found the declaration
consistent or found a discrepancy. Run with:

    .venv/bin/python -m unittest discover -s tests
"""

import os
import sys
import unittest
from datetime import datetime
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as application
from app import (db, User, Declaration, Asset, Liability, Evidence, ReviewLog,
                 DeclarationVersion, Valuation)

HIDDEN_WORDS = ("verified", "discrepancy")
EMAIL_PREFIX = "zz-visibility-"


class OfficialVisibilityTest(unittest.TestCase):
    """No official-facing page or JSON endpoint may expose a verification outcome."""

    @classmethod
    def setUpClass(cls):
        cls.declaration_ids = []
        cls.user_ids = []
        with application.app.app_context():
            owner = User(full_name="ZZ Visibility Owner",
                         email=f"{EMAIL_PREFIX}owner@test.local", role="official",
                         account_status="active", mfa_enabled=False)
            db.session.add(owner)
            db.session.commit()
            cls.owner_id = owner.user_id
            cls.user_ids.append(owner.user_id)

        cls.verified_id = cls._make_declaration("verified")
        cls.discrepancy_id = cls._make_declaration("discrepancy")

        cls.client = application.app.test_client()
        with cls.client.session_transaction() as sess:
            sess["user_id"] = cls.owner_id
            sess["role"] = "official"
            sess["name"] = "ZZ Visibility Owner"

    @classmethod
    def _make_declaration(cls, status):
        with application.app.app_context():
            decl = Declaration(user_id=cls.owner_id, filing_period="2026",
                               annual_income=Decimal("5000000"), status=status,
                               date_submitted=datetime.now(), current_version_no=1)
            db.session.add(decl)
            db.session.commit()
            cls.declaration_ids.append(decl.declaration_id)
            return decl.declaration_id

    @classmethod
    def tearDownClass(cls):
        with application.app.app_context():
            for declaration_id in cls.declaration_ids:
                asset_ids = [item.asset_id for item in
                             Asset.query.filter_by(declaration_id=declaration_id)]
                if asset_ids:
                    Valuation.query.filter(Valuation.asset_id.in_(asset_ids)).delete(
                        synchronize_session=False)
                    db.session.flush()
                    Evidence.query.filter(Evidence.asset_id.in_(asset_ids)).delete(
                        synchronize_session=False)
                    db.session.flush()
                DeclarationVersion.query.filter_by(declaration_id=declaration_id).delete(
                    synchronize_session=False)
                db.session.flush()
                ReviewLog.query.filter_by(declaration_id=declaration_id).delete(
                    synchronize_session=False)
                db.session.flush()
                Asset.query.filter_by(declaration_id=declaration_id).delete(synchronize_session=False)
                db.session.flush()
                Liability.query.filter_by(declaration_id=declaration_id).delete(
                    synchronize_session=False)
                db.session.flush()
                Declaration.query.filter_by(declaration_id=declaration_id).delete(
                    synchronize_session=False)
                db.session.flush()
            User.query.filter(User.user_id.in_(cls.user_ids)).delete(synchronize_session=False)
            db.session.commit()

    def _official_paths(self):
        return ["/dashboard", "/dashboard/declarations/data?length=100",
                "/declaration/new", "/",
                f"/declaration/{self.verified_id}/edit",
                f"/declaration/{self.discrepancy_id}/edit"]

    def test_no_official_page_exposes_the_outcome(self):
        for path in self._official_paths():
            with self.subTest(path=path):
                body = self.client.get(path).get_data(as_text=True).lower()
                for word in HIDDEN_WORDS:
                    self.assertNotIn(word, body,
                                     f"{path} revealed the verification outcome '{word}'")

    def test_dashboard_json_reports_under_verification(self):
        rows = self.client.get("/dashboard/declarations/data?length=100").get_json()["data"]
        reported = {row["declaration_id"]: row["status"] for row in rows
                    if row["declaration_id"] in (self.verified_id, self.discrepancy_id)}
        self.assertEqual(reported.get(self.verified_id), "under_verification")
        self.assertEqual(reported.get(self.discrepancy_id), "under_verification")

    def test_dashboard_json_contains_no_outcome_words(self):
        rows = self.client.get("/dashboard/declarations/data?length=100").get_json()["data"]
        for row in rows:
            text = str(row).lower()
            for word in HIDDEN_WORDS:
                self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
