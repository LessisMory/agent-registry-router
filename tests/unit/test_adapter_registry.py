"""Adapters are looked up by record.binding.adapter; adding a platform needs no router change."""
import unittest

from adapters import factory
from adapters.base import BaseAdapter


class EchoAdapter(BaseAdapter):
    name = "echo-test"

    def invoke(self, record, query, caller_role=None):
        return f"echo: {query}"


class AdapterRegistryTest(unittest.TestCase):
    def tearDown(self):
        factory.ADAPTERS.pop("echo-test", None)

    def test_every_built_in_adapter_is_registered_under_its_name(self):
        for name, cls in factory.ADAPTERS.items():
            self.assertTrue(issubclass(cls, BaseAdapter))
            self.assertEqual(cls.name, name)

    def test_new_platform_only_needs_registration(self):
        factory.register_adapter("echo-test", EchoAdapter)
        adapter = factory.get_adapter({"binding": {"adapter": "echo-test"}})
        self.assertEqual(adapter.invoke({}, "hi"), "echo: hi")

    def test_register_rejects_non_adapters(self):
        with self.assertRaises(TypeError):
            factory.register_adapter("bad", dict)

    def test_unknown_adapter_raises(self):
        with self.assertRaises(ValueError):
            factory.get_adapter({"binding": {"adapter": "nope"}})


if __name__ == "__main__":
    unittest.main()
