"""Regression tests for PySNMP 7.x compatibility, edge cases, and formatter optimizations."""

from __future__ import annotations

import ast
import types

import pytest

from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType

from trishul_smi_pysnmp.formatter import (
    PysnmpFormatter,
    _TEMPLATE_COMPILED,
    _bound_str,
    _map_pysnmp_assign,
    _oid_tuple,
    _pysnmp_syntax_class,
    _tc_named_values,
    _tc_subtypespec,
)


def _exec_in_mib_builder(src: str):
    """Execute generated MIB source against a real PySNMP MibBuilder."""
    pysnmp_builder = pytest.importorskip("pysnmp.smi.builder")
    mb = pysnmp_builder.MibBuilder()
    mod = types.ModuleType("generated_mib")
    mod.__dict__["mibBuilder"] = mb
    exec(compile(src, "<generated_mib>", "exec"), mod.__dict__)
    return mb, mod


class TestPreambleAndImports:
    """Issues #5, #6, #7."""

    def test_empty_module_loads_in_pysnmp_builder(self):
        m = MibModule(name="EMPTY-MIB", language="SMIv2")
        src = PysnmpFormatter().format(m)
        ast.parse(src)
        assert "ObjectType" not in src.split("ASN1")[0]
        _exec_in_mib_builder(src)

    def test_textual_convention_import_mapped(self):
        line = _map_pysnmp_assign(["TEXTUAL-CONVENTION", "DisplayString"], "SNMPv2-TC")
        assert "'TextualConvention'" in line
        assert "TEXTUAL-CONVENTION" not in line
        assert "TextualConvention, DisplayString" in line

        m = MibModule(
            name="TC-IMPORT-MIB",
            language="SMIv2",
            imports={"SNMPv2-TC": ["TEXTUAL-CONVENTION", "DisplayString"]},
        )
        src = PysnmpFormatter().format(m)
        _exec_in_mib_builder(src)

    def test_conformance_objects_load_without_explicit_imports(self):
        grp = MibObject(
            name="testGroup",
            oid="1.3.6.1.4.1.99999.1",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 1],
            object_type="OBJECT-GROUP",
            status="current",
        )
        m = MibModule(name="CONF-MIB", language="SMIv2", objects={"testGroup": grp})
        src = PysnmpFormatter().format(m)
        mb, _ = _exec_in_mib_builder(src)
        assert mb.import_symbols("CONF-MIB", "testGroup")[0] is not None


class TestBitsAndNamedValues:
    """Issue #8."""

    def test_bits_omits_single_value_constraint_and_emits_named_values(self):
        bits_tc = MibType(
            name="FeatureFlags",
            base_type="BITS",
            constraints={"kind": "bits", "data": [["alpha", 0], ["beta", 1]]},
        )
        m = MibModule(name="BITS-MIB", language="SMIv2", types={"FeatureFlags": bits_tc})
        src = PysnmpFormatter().format(m)
        assert "SingleValueConstraint" not in src.split("# --- Export")[0].split("# --- TEXTUAL-CONVENTION")[1]
        assert "NamedValues(('alpha', 0), ('beta', 1))" in src

        mb, _ = _exec_in_mib_builder(src)
        (cls,) = mb.import_symbols("BITS-MIB", "FeatureFlags")
        val = cls(b"\x80")
        assert "alpha" in val.prettyPrint()

    def test_enum_emits_both_single_value_constraint_and_named_values(self):
        enum_tc = MibType(
            name="AdminState",
            base_type="INTEGER",
            constraints={"kind": "enum", "data": [("up", 1), ("down", 2)]},
        )
        m = MibModule(name="ENUM-MIB", language="SMIv2", types={"AdminState": enum_tc})
        src = PysnmpFormatter().format(m)
        assert "SingleValueConstraint(1, 2)" in src
        assert "NamedValues(('up', 1), ('down', 2))" in src

        mb, _ = _exec_in_mib_builder(src)
        (cls,) = mb.import_symbols("ENUM-MIB", "AdminState")
        assert cls(1).prettyPrint() == "up"

    def test_tc_subtypespec_bits_returns_empty(self):
        assert _tc_subtypespec({"kind": "bits", "data": [["a", 0]]}) == ""

    def test_tc_subtypespec_union_skips_bits_only_member(self):
        res = _tc_subtypespec(
            {
                "kind": "union",
                "data": [
                    {"kind": "bits", "data": [["a", 0]]},
                    {"kind": "range", "data": [[1, 5]]},
                ],
            }
        )
        assert res == "ConstraintsUnion(ValueRangeConstraint(1, 5))"

    def test_inline_constrained_bits_object_loads(self):
        obj = MibObject(
            name="myFlags",
            oid="1.3.6.1.4.1.99999.2",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 2],
            object_type="OBJECT-TYPE",
            syntax="BITS",
            constraints={"kind": "bits", "data": [["bit0", 0], ["bit1", 1]]},
        )
        m = MibModule(name="INLINE-BITS-MIB", language="SMIv2", objects={"myFlags": obj})
        src = PysnmpFormatter().format(m)
        assert "namedValues = NamedValues(('bit0', 0), ('bit1', 1))" in src
        _exec_in_mib_builder(src)


class TestNoneGuardsAndExportFiltering:
    """Issues #9, #10."""

    def test_none_syntax_with_constraints_does_not_crash(self):
        obj = MibObject(
            name="constrainedNone",
            oid="1.3.6.1.4.1.99999.3",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 3],
            object_type="OBJECT-TYPE",
            syntax=None,
            constraints={"kind": "range", "data": [[1, 10]]},
        )
        m = MibModule(name="NONE-MIB", language="SMIv2", objects={"constrainedNone": obj})
        src = PysnmpFormatter().format(m)
        ast.parse(src)
        assert _pysnmp_syntax_class(None) == "OctetString"
        _exec_in_mib_builder(src)

    def test_none_base_type_does_not_crash(self):
        tc = MibType(name="WeirdTC", base_type=None)
        m = MibModule(name="NONE-TC-MIB", language="SMIv2", types={"WeirdTC": tc})
        src = PysnmpFormatter().format(m)
        ast.parse(src)
        assert "class WeirdTC(TextualConvention, OctetString):" in src
        _exec_in_mib_builder(src)

    def test_table_and_row_do_not_emit_type_wrappers(self):
        row_type = MibType(name="DemoEntry", base_type="SEQUENCE")
        table = MibObject(
            name="demoTable",
            oid="1.3.6.1.4.1.99999.10",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 10],
            object_type="OBJECT-TYPE",
            syntax="SEQUENCE OF DemoEntry",
            constraints={"kind": "range", "data": [[1, 5]]},
        )
        row = MibObject(
            name="demoEntry",
            oid="1.3.6.1.4.1.99999.10.1",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 10, 1],
            object_type="OBJECT-TYPE",
            syntax="DemoEntry",
            index=["demoIndex"],
            constraints={"kind": "range", "data": [[1, 5]]},
        )
        col = MibObject(
            name="demoIndex",
            oid="1.3.6.1.4.1.99999.10.1.1",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 10, 1, 1],
            object_type="OBJECT-TYPE",
            syntax="Integer32",
            constraints={"kind": "range", "data": [[1, 100]]},
        )
        m = MibModule(
            name="TABLE-MIB",
            language="SMIv2",
            types={"DemoEntry": row_type},
            objects={"demoTable": table, "demoEntry": row, "demoIndex": col},
        )
        src = PysnmpFormatter().format(m)
        assert "class _demoTable_Type" not in src
        assert "class _demoEntry_Type" not in src
        assert "class _demoIndex_Type" in src
        _exec_in_mib_builder(src)

    def test_trap_type_not_exported_without_definition(self):
        trap = MibObject(
            name="myTrap",
            oid="1.3.6.1.4.1.99999.9",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 9],
            object_type="TRAP-TYPE",
        )
        scalar = MibObject(
            name="myScalar",
            oid="1.3.6.1.4.1.99999.1",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 1],
            object_type="OBJECT-TYPE",
            syntax="Integer32",
        )
        m = MibModule(
            name="TRAP-MIB",
            language="SMIv2",
            objects={"myTrap": trap, "myScalar": scalar},
        )
        src = PysnmpFormatter().format(m)
        export_block = src[src.index("exportSymbols") :]
        assert "myTrap" not in export_block
        assert "'myScalar': myScalar" in export_block
        _exec_in_mib_builder(src)


class TestSyntaxEscapingAndHyphenatedTC:
    """Issue #11."""

    def test_hyphenated_tc_name_emits_valid_python(self):
        tc = MibType(name="My-TC", base_type="Integer32")
        m = MibModule(name="HYPH-MIB", language="SMIv2", types={"My-TC": tc})
        src = PysnmpFormatter().format(m)
        ast.parse(src)
        assert "class My_TC(TextualConvention, Integer32):" in src
        assert "'My-TC': My_TC" in src
        mb, _ = _exec_in_mib_builder(src)
        assert mb.import_symbols("HYPH-MIB", "My-TC")[0] is not None

    def test_quotes_in_non_description_literals_are_escaped(self):
        tc = MibType(
            name="QuotedTC",
            base_type="OCTET STRING",
            display_hint='1"a',
            status="cur'rent",
        )
        obj = MibObject(
            name="quotedObj",
            oid="1.3.6.1.4.1.99999.4",
            oid_path=[1, 3, 6, 1, 4, 1, 99999, 4],
            object_type="OBJECT-TYPE",
            syntax="Integer32",
            status="dep'recated",
            max_access="read'only",
        )
        mi = MibObject(
            name="quotedMod",
            oid="1.3.6.1.4.1.99999",
            oid_path=[1, 3, 6, 1, 4, 1, 99999],
            object_type="MODULE-IDENTITY",
            status="cur'rent",
        )
        m = MibModule(
            name="ESC-MIB",
            language="SMIv2",
            types={"QuotedTC": tc},
            objects={"quotedMod": mi, "quotedObj": obj},
            revisions=[{"date": "2020'01010000Z", "description": "test"}],
        )
        src = PysnmpFormatter().format(m)
        ast.parse(src)


class TestConstraintsAndTypeMappings:
    """Issue #12."""

    def test_tuple_enum_entries_accepted(self):
        assert _tc_subtypespec({"kind": "enum", "data": [("up", 1), ("down", 2)]}) == (
            "SingleValueConstraint(1, 2)"
        )
        assert _tc_named_values({"kind": "enum", "data": [("up", 1), ("down", 2)]}) == (
            "NamedValues(('up', 1), ('down', 2))"
        )

    def test_empty_enum_returns_empty_string(self):
        assert _tc_subtypespec({"kind": "enum", "data": []}) == ""
        assert _tc_subtypespec({"kind": "enum", "data": [("only_one",)]}) == ""
        tc = MibType(
            name="EmptyEnumTC",
            base_type="INTEGER",
            constraints={"kind": "enum", "data": []},
        )
        m = MibModule(name="EMPTY-ENUM-MIB", language="SMIv2", types={"EmptyEnumTC": tc})
        src = PysnmpFormatter().format(m)
        assert "SingleValueConstraint()" not in src
        _exec_in_mib_builder(src)

    def test_type_aware_min_max_bounds(self):
        assert _bound_str("MIN", "Integer32") == "-2147483648"
        assert _bound_str("MAX", "Integer32") == "2147483647"
        assert _bound_str("MIN", "Unsigned32") == "0"
        assert _bound_str("MAX", "Unsigned32") == "4294967295"
        assert _bound_str("MAX", "Gauge32") == "4294967295"
        assert _bound_str("MAX", "Counter32") == "4294967295"
        assert _bound_str("MAX", "Counter64") == "18446744073709551615"
        assert _tc_subtypespec({"kind": "range", "data": [["MIN", "MAX"]]}, "Integer32") == (
            "ValueRangeConstraint(-2147483648, 2147483647)"
        )
        tcs = {
            "SignedRange": MibType(
                name="SignedRange",
                base_type="Integer32",
                constraints={"kind": "range", "data": [["MIN", "MAX"]]},
            ),
            "Counter64Range": MibType(
                name="Counter64Range",
                base_type="Counter64",
                constraints={"kind": "range", "data": [["MIN", "MAX"]]},
            ),
        }
        m = MibModule(name="BOUNDS-MIB", language="SMIv2", types=tcs)
        src = PysnmpFormatter().format(m)
        assert "ValueRangeConstraint(-2147483648, 2147483647)" in src
        assert "ValueRangeConstraint(0, 18446744073709551615)" in src
        _exec_in_mib_builder(src)

    def test_opaque_tc_inherits_opaque(self):
        assert _pysnmp_syntax_class("Opaque") == "Opaque"
        tc = MibType(name="MyOpaque", base_type="Opaque")
        m = MibModule(name="OPAQUE-MIB", language="SMIv2", types={"MyOpaque": tc})
        src = PysnmpFormatter().format(m)
        assert "class MyOpaque(TextualConvention, Opaque):" in src
        _exec_in_mib_builder(src)


class TestCachingAndDeadWorkElimination:
    """Issues #13, #14."""

    def test_compiled_template_is_reused_across_instances(self):
        f1 = PysnmpFormatter()
        f2 = PysnmpFormatter(no_texts=True)
        assert f1._tmpl is _TEMPLATE_COMPILED
        assert f2._tmpl is _TEMPLATE_COMPILED

    def test_import_reverse_map_skipped_without_indices_or_notification_members(self):
        calls = 0

        class CountingModule(MibModule):
            def import_reverse_map(self):
                nonlocal calls
                calls += 1
                return super().import_reverse_map()

        m = CountingModule(name="NO-NOTIF-MIB", language="SMIv2")
        PysnmpFormatter().format(m)
        assert calls == 0

    def test_oid_tuple_multiple_arcs(self):
        assert _oid_tuple([1, 3, 6, 1]) == "(1, 3, 6, 1,)"


@pytest.mark.parametrize("no_texts", [False, True])
def test_row_indices_keep_imported_source_modules_and_order(no_texts):
    row = MibObject(
        name="demoEntry",
        oid="1.3.6.1.4.1.99999.11.1",
        oid_path=[1, 3, 6, 1, 4, 1, 99999, 11, 1],
        object_type="OBJECT-TYPE",
        syntax="DemoEntry",
        index=["remoteIndex", "localIndex"],
        description="Example indexed row.",
    )
    local_index = MibObject(
        name="localIndex",
        oid="1.3.6.1.4.1.99999.11.1.1",
        oid_path=[1, 3, 6, 1, 4, 1, 99999, 11, 1, 1],
        object_type="OBJECT-TYPE",
        syntax="Integer32",
    )
    module = MibModule(
        name="DEMO-TABLE-MIB",
        language="SMIv2",
        imports={"DEMO-SHARED-MIB": ["remoteIndex"]},
        types={"DemoEntry": MibType(name="DemoEntry", base_type="SEQUENCE")},
        objects={"demoEntry": row, "localIndex": local_index},
    )

    source = PysnmpFormatter(no_texts=no_texts).format(module)
    calls = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "setIndexNames"
    ]
    assert len(calls) == 1
    assert [ast.literal_eval(argument) for argument in calls[0].args] == [
        (0, "DEMO-SHARED-MIB", "remoteIndex"),
        (0, "DEMO-TABLE-MIB", "localIndex"),
    ]
    assert ("Example indexed row." in source) == (not no_texts)
