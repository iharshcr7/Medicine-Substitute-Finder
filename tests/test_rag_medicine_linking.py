"""Deterministic document-to-medicine linking tests."""

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase  # noqa: E402

if BACKEND_AVAILABLE:
    from sqlalchemy import text

    from app.models import DosageForm, Ingredient, Manufacturer, Medicine


class MedicineLinkingTest(RagApiTestCase):
    def setUp(self):
        super().setUp()
        with self.test_engine.begin() as connection:
            connection.execute(text(
                "TRUNCATE price_history, ingredients, medicines, manufacturers, "
                "dosage_forms, data_sources RESTART IDENTITY CASCADE"
            ))
        self.medicine_ids = {}
        self.seed_medicines()

    def seed_medicines(self):
        with self.Session() as session:
            tablet = DosageForm(name="tablet")
            syrup = DosageForm(name="syrup")
            capsule = DosageForm(name="capsule")
            acme = Manufacturer(company_name="Acme Pharma Ltd")
            other = Manufacturer(company_name="Other Pharma")

            def add(key, brand, manufacturer, dosage_form, ingredients):
                medicine = Medicine(
                    source_product_id=str(2000 + len(self.medicine_ids)),
                    brand_name=brand, generic_name=ingredients[0][0],
                    manufacturer=manufacturer, dosage_form=dosage_form,
                    release_type="unspecified", pack_size="10.0 strip",
                    is_active=True,
                )
                medicine.ingredients = [
                    Ingredient(
                        name=name, strength_value=Decimal(value), strength_unit=unit,
                        denominator_value=Decimal(denominator) if denominator else None,
                        denominator_unit=denominator_unit,
                    )
                    for name, value, unit, denominator, denominator_unit in ingredients
                ]
                session.add(medicine)
                session.flush()
                self.medicine_ids[key] = medicine.id

            amoxi_clav = [("Amoxycillin", "500", "mg", None, None),
                          ("Clavulanic Acid", "125", "mg", None, None)]
            add("amoxi_clav", "Amoxi Clav Tablet", acme, tablet, amoxi_clav)
            add("other_manufacturer", "Amoxi Clav Tablet", other, tablet, amoxi_clav)
            add("other_strength", "Amoxi Clav Tablet", acme, tablet,
                [("Amoxycillin", "250", "mg", None, None),
                 ("Clavulanic Acid", "125", "mg", None, None)])
            add("other_ingredient", "Amoxi Clav Tablet", acme, tablet,
                [("Amoxycillin", "500", "mg", None, None),
                 ("Tazobactam", "125", "mg", None, None)])
            add("capsule", "Amoxi Clav Tablet", acme, capsule, amoxi_clav)
            add("ambroxol", "Ambroxol Syrup", acme, syrup,
                [("Ambroxol", "30", "mg", "5", "ml")])
            add("ambroxol_one_ml", "Ambroxol One Syrup", acme, syrup,
                [("Ambroxol", "30", "mg", "1", "ml")])
            add("paracetamol", "Paracetamol Tablet", acme, tablet,
                [("Paracetamol", "500", "mg", None, None)])
            session.commit()

    # ------------------------------------------------------------- helpers

    def document_metadata(self, *, brand="Amoxi Clav Tablet",
                          manufacturer="Acme Pharma Ltd", dosage_form="tablet",
                          ingredients=None, country="India",
                          jurisdiction="India-CDSCO"):
        return {
            "brand_name": brand,
            "manufacturer": manufacturer,
            "dosage_form": dosage_form,
            "country": country,
            "jurisdiction": jurisdiction,
            "active_ingredients": json.dumps(ingredients if ingredients is not None else [
                {"name": "Amoxycillin", "strength_value": "500", "strength_unit": "mg"},
                {"name": "Clavulanic Acid", "strength_value": "125", "strength_unit": "mg"},
            ]),
        }

    def approved_document(self, **identity) -> dict:
        metadata = self.document_metadata(**identity)
        document = self.upload_document(metadata=self.required_metadata(**metadata))
        self.assertEqual(self.verify_licence(
            document["id"], jurisdiction=metadata["jurisdiction"]).status_code, 200)
        self.assertEqual(self.verify_source(
            document["id"],
            country=metadata["country"],
            jurisdiction=metadata["jurisdiction"],
        ).status_code, 200)
        self.assertEqual(self.approve(document["id"]).status_code, 200)
        return document

    def propose(self, document_id, medicine_key, link_type="product_level"):
        return self.post(f"/api/v1/rag/documents/{document_id}/medicine-links", {
            "medicine_id": self.medicine_ids[medicine_key],
            "link_type": link_type,
            "reason": "Identity checked against the label",
        })

    def links(self, document_id) -> dict:
        response = self.get(f"/api/v1/rag/documents/{document_id}/medicine-links")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def eligibility(self, document_id) -> dict:
        return self.get(f"/api/v1/rag/documents/{document_id}/eligibility").json()

    # ------------------------------------------------------------- tests

    def test_exact_product_level_match_can_be_proposed(self):
        document = self.approved_document()
        response = self.propose(document["id"], "amoxi_clav")
        self.assertEqual(response.status_code, 201, response.text)
        link = response.json()
        self.assertEqual(link["link_status"], "pending_review")
        self.assertTrue(all(link["match_basis"]["comparisons"][key] for key in (
            "brand", "manufacturer", "dosage_form", "ingredient_names",
            "strength_evidence", "strengths")))
        self.assertFalse(link["match_basis"]["release_type_inferred"])
        self.assertFalse(link["match_basis"]["fuzzy_matching_used"])

    def test_approved_product_link_provides_product_scope(self):
        document = self.approved_document()
        link = self.propose(document["id"], "amoxi_clav").json()
        approved = self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links/{link['id']}/approve",
            {"reason": "Verified"},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["link_status"], "approved")
        evaluation = self.eligibility(document["id"])
        self.assertIn("product_specific", evaluation["evidence_scopes"])

    def test_manufacturer_mismatch_rejected(self):
        document = self.approved_document(manufacturer="Other Pharma")
        response = self.propose(document["id"], "amoxi_clav")
        self.assertEqual(response.status_code, 400)
        self.assertIn("manufacturer_mismatch", response.json()["detail"])

    def test_brand_mismatch_rejected_without_fuzzy_matching(self):
        document = self.approved_document(brand="Amoxi Clav Tab")
        response = self.propose(document["id"], "amoxi_clav")
        self.assertEqual(response.status_code, 400)
        self.assertIn("brand_mismatch", response.json()["detail"])

    def test_ingredient_mismatch_rejected(self):
        document = self.approved_document(ingredients=[
            {"name": "Amoxycillin", "strength_value": "500", "strength_unit": "mg"},
            {"name": "NotAnIngredient", "strength_value": "125", "strength_unit": "mg"},
        ])
        response = self.propose(document["id"], "amoxi_clav")
        self.assertEqual(response.status_code, 400)
        self.assertIn("ingredient_composition_mismatch", response.json()["detail"])

    def test_strength_mismatch_rejected(self):
        document = self.approved_document(ingredients=[
            {"name": "Amoxycillin", "strength_value": "250", "strength_unit": "mg"},
            {"name": "Clavulanic Acid", "strength_value": "125", "strength_unit": "mg"},
        ])
        response = self.propose(document["id"], "amoxi_clav")
        self.assertEqual(response.status_code, 400)
        self.assertIn("strength_mismatch", response.json()["detail"])

    def test_concentration_denominator_mismatch_rejected(self):
        document = self.approved_document(
            brand="Ambroxol Syrup", manufacturer="Acme Pharma Ltd",
            dosage_form="syrup",
            ingredients=[{"name": "Ambroxol", "strength_value": "30",
                          "strength_unit": "mg", "denominator_value": "1",
                          "denominator_unit": "ml"}],
        )
        response = self.propose(document["id"], "ambroxol", link_type="composition_group")
        self.assertEqual(response.status_code, 400)
        self.assertIn("strength_mismatch", response.json()["detail"])

    def test_dosage_form_mismatch_rejected(self):
        document = self.approved_document(dosage_form="capsule")
        response = self.propose(document["id"], "amoxi_clav")
        self.assertEqual(response.status_code, 400)
        self.assertIn("dosage_form_mismatch", response.json()["detail"])

    def test_international_document_cannot_product_link_to_indian_medicine(self):
        document = self.approved_document(
            country="United States", jurisdiction="US-FDA"
        )
        response = self.propose(document["id"], "amoxi_clav")
        self.assertEqual(response.status_code, 400)
        self.assertIn("cross_jurisdiction_product_link_forbidden",
                      response.json()["detail"])

    def test_composition_group_link_does_not_imply_product_scope(self):
        document = self.approved_document(brand="Different Brand Tablet")
        link = self.propose(document["id"], "amoxi_clav",
                            link_type="composition_group").json()
        self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links/{link['id']}/approve",
            {"reason": "Composition verified"},
        )
        evaluation = self.eligibility(document["id"])
        self.assertIn("composition_group", evaluation["evidence_scopes"])
        self.assertNotIn("product_specific", evaluation["evidence_scopes"])

    def test_ingredient_link_is_not_product_level(self):
        document = self.approved_document(ingredients=[{"name": "Amoxycillin"}])
        link = self.propose(document["id"], "amoxi_clav",
                            link_type="ingredient_level").json()
        self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links/{link['id']}/approve",
            {"reason": "Ingredient identified"},
        )
        evaluation = self.eligibility(document["id"])
        self.assertEqual(evaluation["evidence_scopes"], ["ingredient_level"])

    def test_rejected_links_remain_in_history(self):
        document = self.approved_document()
        link = self.propose(document["id"], "amoxi_clav").json()
        rejected = self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links/{link['id']}/reject",
            {"reason": "Wrong product"},
        )
        self.assertEqual(rejected.status_code, 200)
        history = self.links(document["id"])
        self.assertEqual([item["link_status"] for item in history["items"]], ["rejected"])
        self.assertEqual(self.propose(document["id"], "amoxi_clav").status_code, 201)

    def test_revoked_link_is_no_longer_eligible(self):
        document = self.approved_document()
        link = self.propose(document["id"], "amoxi_clav").json()
        self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links/{link['id']}/approve",
            {"reason": "Verified"},
        )
        revoked = self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links/{link['id']}/revoke",
            {"reason": "Superseded"},
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(revoked.json()["link_status"], "revoked")
        evaluation = self.eligibility(document["id"])
        self.assertEqual(evaluation["evidence_scopes"], ["general"])

    def test_duplicate_active_link_prevented(self):
        document = self.approved_document()
        self.assertEqual(self.propose(document["id"], "amoxi_clav").status_code, 201)
        self.assertEqual(self.propose(document["id"], "amoxi_clav").status_code, 400)

    def test_unknown_medicine_returns_404(self):
        document = self.approved_document()
        response = self.post(f"/api/v1/rag/documents/{document['id']}/medicine-links", {
            "medicine_id": 999999,
            "link_type": "product_level",
            "reason": "test",
        })
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
