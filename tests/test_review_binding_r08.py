from dataclasses import replace
import unittest

from noosphere_lite.provenance_r08 import DerivedRef, ReviewedAbstraction, SourceRef
from noosphere_lite.review_binding_r08 import approval_digest, scoped_approval_digest


class ReviewBindingTests(unittest.TestCase):
    def setUp(self):
        self.a = SourceRef("s1", "v1", "p1")
        self.b = SourceRef("s2", "v2", "p2")
        self.review = ReviewedAbstraction(DerivedRef("out", (self.a, self.b)),
                                          "research", "Данные: café")

    def digest(self, review=None, request="request", principal="reviewer"):
        return approval_digest(request, principal, review or self.review)

    def test_recreated_review_matches_exact_value(self):
        cloned = ReviewedAbstraction(DerivedRef("out", (replace(self.a), replace(self.b))),
                                     "research", "Данные: café")
        self.assertEqual(self.digest(), self.digest(cloned))
        self.assertEqual(len(self.digest()), 64)

    def test_principal_and_request_each_change_binding(self):
        self.assertNotEqual(self.digest(), self.digest(request="new-request"))
        self.assertNotEqual(self.digest(), self.digest(principal="another-reviewer"))

    def test_all_approved_fields_change_binding(self):
        ref = self.review.provenance
        variants = [
            replace(self.review, department="other"),
            replace(self.review, text=self.review.text + " "),
            replace(self.review, text="Данные: cafe\u0301"),
            replace(self.review, provenance=replace(ref, record_id="elsewhere")),
        ]
        for refs in [(self.b, self.a), (replace(self.a, record_id="s3"), self.b),
                     (replace(self.a, version="v3"), self.b),
                     (replace(self.a, policy_version="p3"), self.b)]:
            variants.append(replace(self.review, provenance=replace(ref, sources=refs)))
        for variant in variants:
            with self.subTest(variant=variant):
                self.assertNotEqual(self.digest(), self.digest(variant))

    def test_binding_rejects_empty_or_oversized_inputs(self):
        with self.assertRaises(ValueError):
            self.digest(request=" ")
        with self.assertRaises(ValueError):
            self.digest(principal="é" * 129)
        with self.assertRaises(ValueError):
            self.digest(replace(self.review, text="é" * 2049))
        for refs in [(), (self.a,) * 4097]:
            with self.subTest(count=len(refs)), self.assertRaises(ValueError):
                self.digest(replace(self.review,
                            provenance=replace(self.review.provenance, sources=refs)))

    def test_v2_binds_project_and_scope_without_changing_v1(self):
        def v2(project="p1", scope="a" * 64):
            return scoped_approval_digest("request", "reviewer", self.review,
                                          project=project, scope_version=scope)
        self.assertNotEqual(v2(), self.digest())
        self.assertNotEqual(v2(), v2(project="p2"))
        self.assertNotEqual(v2(), v2(scope="b" * 64))
        with self.assertRaises(ValueError):
            v2(scope="stale-token")
