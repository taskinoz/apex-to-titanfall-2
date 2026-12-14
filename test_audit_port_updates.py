"""Exercise external Apex storage and reject truncated BSP inventories."""
from pathlib import Path
import struct
import tempfile
import unittest

from audit_port_updates import inventory


class InventoryTests(unittest.TestCase):
    def fixture(self, root, version=47, payload=b''):
        path = Path(root)/'map.bsp'
        header = bytearray(2064)
        struct.pack_into('<4s3I', header, 0, b'rBSP', version, 30, 127)
        struct.pack_into('<4I', header, 16, 2064 if version == 37 else 0, len(payload), 0, 0)
        path.write_bytes(header + (payload if version == 37 else b''))
        if version == 47:
            Path(str(path)+'.0000.bsp_lump').write_bytes(payload)
        return path

    def test_apex_external_entities_and_partitions(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.fixture(root, payload=b'{"classname" "worldspawn"}\0')
            path.with_name('map_env.ent').write_bytes(b'ENTITIES01\n{"classname" "light"}')
            row = inventory(path)
            self.assertEqual(row['entities'], {'light': 1, 'worldspawn': 1})
            self.assertNotIn('world_triangles', row)

    def test_tf2_embedded_entities(self):
        with tempfile.TemporaryDirectory() as root:
            row = inventory(self.fixture(root, 37, b'{"classname" "light_environment"}'))
            self.assertEqual(row['entities'], {'light_environment': 1})
            self.assertEqual(row['visibility_cells'], 0)

    def test_truncated_external_lump(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.fixture(root, payload=b'123')
            Path(str(path)+'.0000.bsp_lump').write_bytes(b'1')
            with self.assertRaisesRegex(ValueError, 'length'):
                inventory(path)

    def test_missing_external_lump_is_not_read_from_header(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.fixture(root, payload=b'123')
            Path(str(path)+'.0000.bsp_lump').unlink()
            with self.assertRaisesRegex(ValueError, 'range'):
                inventory(path)

    def test_invalid_header(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'map.bsp'
            path.write_bytes(b'rBSP')
            with self.assertRaisesRegex(ValueError, 'header'):
                inventory(path)


if __name__ == '__main__':
    unittest.main()
