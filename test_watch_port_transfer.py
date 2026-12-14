import json
from pathlib import Path
import tempfile
import unittest

from watch_port_transfer import observe


class TransferTests(unittest.TestCase):
    def populate(self, root):
        for name in ('scene.json', 'bake.json', 'bake-triangles.bin',
                     'bake-jobs.bin', 'bake-casters.bin'):
            path = root/'skulltown'/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'input')
        merged = root/'level-paks/mp_skulltown/merged'
        (merged/'assets').mkdir(parents=True)
        (merged/'build.json').write_text('{}')

    def test_gap_between_folders_is_not_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            root, state = Path(folder)/'incoming', Path(folder)/'state.json'
            root.mkdir()
            observe(root, state, now=0)
            self.assertEqual(observe(root, state, now=3600)['status'], 'copying')

    def test_requires_quiet_period_after_second_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            root, state = Path(folder)/'incoming', Path(folder)/'state.json'
            root.mkdir()
            observe(root, state, now=0)
            self.populate(root)
            self.assertEqual(observe(root, state, now=3600)['status'], 'copying')
            self.assertEqual(observe(root, state, now=4499)['status'], 'copying')
            self.assertEqual(observe(root, state, now=4500)['status'], 'ready')
            (root/'skulltown/bake-jobs.bin').write_bytes(b'continued-copy')
            self.assertEqual(observe(root, state, now=4600)['status'], 'copying')

    def test_preserves_scheduler_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root, state = Path(folder)/'incoming', Path(folder)/'state.json'
            root.mkdir()
            row = observe(root, state, now=0)
            row['scheduled_task_id'] = 'watcher-id'
            state.write_text(json.dumps(row))
            self.assertEqual(observe(root, state, now=1)['scheduled_task_id'], 'watcher-id')

    def test_partial_file_blocks_readiness_even_when_quiet(self):
        with tempfile.TemporaryDirectory() as folder:
            root, state = Path(folder)/'incoming', Path(folder)/'state.json'
            self.populate(root)
            (root/'skulltown/texture.dds.download').write_bytes(b'partial')
            observe(root, state, now=0)
            row = observe(root, state, now=3600)
            self.assertEqual(row['status'], 'copying')
            self.assertEqual(row['partial_files'], 1)


if __name__ == '__main__':
    unittest.main()
