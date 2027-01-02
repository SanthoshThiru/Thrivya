import unittest

from scripts.phase6_2_mapping_audit import audit_rows


class Phase62MappingAuditTests(unittest.TestCase):
    def test_counts_statuses_and_pending_queue(self):
        rows = [
            {
                "source_group": "software", "source_file": "software.csv",
                "onet_skill": "Java", "onet_skill_key": "java",
                "review_status": "APPROVED", "canonical_skill": "Java",
                "esco_uri": "http://example.test/java",
            },
            {
                "source_group": "essential", "source_file": "essential.csv",
                "onet_skill": "Critical Thinking", "onet_skill_key": "critical thinking",
                "review_status": "PENDING", "canonical_skill": "think critically",
                "esco_uri": "http://example.test/critical",
            },
            {
                "source_group": "software", "source_file": "software.csv",
                "onet_skill": "Unknown Tool", "onet_skill_key": "unknown tool",
                "review_status": "UNMATCHED", "canonical_skill": "",
                "esco_uri": "",
            },
        ]
        result = audit_rows(rows)
        self.assertEqual(result["local_rows"], 3)
        self.assertEqual(result["status_counts"]["APPROVED"], 1)
        self.assertEqual(result["status_counts"]["PENDING"], 1)
        self.assertEqual(result["status_counts"]["UNMATCHED"], 1)
        self.assertEqual(result["pending_review_count"], 1)
        self.assertEqual(result["approved_missing_canonical_or_uri"], [])
        self.assertEqual(result["duplicate_skill_keys_by_source"]["software"], [])

    def test_flags_approved_mapping_without_uri(self):
        rows = [{
            "source_group": "essential", "source_file": "essential.csv",
            "onet_skill": "Math", "onet_skill_key": "math",
            "review_status": "APPROVED", "canonical_skill": "Mathematics",
            "esco_uri": "",
        }]
        result = audit_rows(rows)
        self.assertEqual(len(result["approved_missing_canonical_or_uri"]), 1)


if __name__ == "__main__":
    unittest.main()
