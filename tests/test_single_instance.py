import os
import unittest
import uuid

from unipus_helper.single_instance import acquire_single_instance, release_single_instance


class SingleInstanceTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows named mutex behavior")
    def test_second_launch_is_rejected_until_first_releases_mutex(self):
        name = f"Local\\UnipusAI-Helper-Test-{uuid.uuid4().hex}"
        first = acquire_single_instance(name)
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(acquire_single_instance(name))
        finally:
            release_single_instance(first)

        second = acquire_single_instance(name)
        self.assertIsNotNone(second)
        release_single_instance(second)


if __name__ == "__main__":
    unittest.main()
