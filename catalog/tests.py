from django.test import TestCase

from catalog.models import Skill
from catalog.taxonomy import TaxonomyError, import_taxonomy, parse_taxonomy


class TaxonomyImportTests(TestCase):
    def test_official_graph_is_loaded_by_migration_with_original_ids(self):
        self.assertEqual(Skill.objects.filter(kind=Skill.Kind.OFFICIAL).count(), 100)
        golang = Skill.objects.get(official_id=52)
        self.assertEqual(golang.name, "Golang")
        self.assertEqual(golang.key, "52")
        # parent_id is kept as a category, e.g. Kotlin sits under Android.
        self.assertEqual(Skill.objects.get(official_id=124).parent.official_id, 110)

    def test_import_is_idempotent(self):
        raw = [{"id": 52, "name": "Golang", "parent_id": None}]
        import_taxonomy(Skill, raw)
        import_taxonomy(Skill, raw)
        self.assertEqual(Skill.objects.filter(official_id=52).count(), 1)

    def test_rejects_duplicate_ids(self):
        with self.assertRaisesMessage(TaxonomyError, "Duplicate"):
            parse_taxonomy([{"id": 1, "name": "A"}, {"id": 1, "name": "B"}])

    def test_rejects_unknown_parent(self):
        with self.assertRaisesMessage(TaxonomyError, "unknown parent"):
            parse_taxonomy([{"id": 1, "name": "A", "parent_id": 9}])

    def test_rejects_category_cycles(self):
        with self.assertRaisesMessage(TaxonomyError, "cycle"):
            parse_taxonomy(
                [{"id": 1, "name": "A", "parent_id": 2}, {"id": 2, "name": "B", "parent_id": 1}]
            )

    def test_extended_keys_cannot_collide_with_official_keys(self):
        self.assertEqual(Skill.extended_key("Go concurrency"), "x-go-concurrency")
        self.assertFalse(Skill.extended_key("52").isdigit())
