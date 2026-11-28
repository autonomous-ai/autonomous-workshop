"""ADR 0092: the owner's filament and Bought Part catalogues."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from workshop.errors import ContractError
from workshop.wish.catalogues import (
    BOUGHT_PART_HEX,
    BOUGHT_PARTS_FILE,
    CATALOGUE_DIRECTORY,
    FILAMENTS_FILE,
    load_catalogues,
    parse_catalogues,
)


def _filaments():
    return {"schema_version": 1, "filaments": [
        {"id": "navy", "name": "Navy", "hex": "#1f2a44", "kind": "opaque", "confirmed": True},
        {"id": "glow", "name": "Glow", "hex": "#d8f0c8", "kind": "glow", "confirmed": False},
    ]}


def _bought():
    return {"schema_version": 1, "parts": [
        {"id": "steel-pin-1.5x29.5", "name": "Steel pin", "category": "fastener",
         "sizes": [{"what": "diameter", "mm": [1.5]}, {"what": "length", "mm": [29.5]}],
         "pack": 50, "source": "A named shop", "confirmed": True},
        {"id": "led-3v-warm-white", "name": "Micro LED", "category": "lamp",
         "sizes": [{"what": "bead diameter", "max_mm": [2.2]}],
         "pack": None, "source": None, "confirmed": False},
        {"id": "tweezers", "name": "Tweezers", "category": "tool", "sizes": [],
         "pack": None, "source": None, "confirmed": False},
    ]}


class CatalogueTest(unittest.TestCase):
    def _refused(self, filaments, bought):
        with self.assertRaises(ContractError) as caught:
            parse_catalogues(filaments, bought)
        return str(caught.exception)

    def test_both_catalogues_parse(self):
        catalogues = parse_catalogues(_filaments(), _bought())
        self.assertEqual(catalogues.filaments["glow"].kind, "glow")
        self.assertEqual(catalogues.parts["steel-pin-1.5x29.5"].pack, 50)
        self.assertTrue(catalogues.parts["tweezers"].material)
        self.assertFalse(catalogues.parts["led-3v-warm-white"].material)

    def test_a_confirmed_bought_part_needs_its_pack_and_source(self):
        bought = _bought()
        bought["parts"][0]["source"] = None
        self.assertIn("is confirmed, so it needs its pack size and source", self._refused(_filaments(), bought))

    def test_a_unit_price_is_optional_and_stays_out_of_the_snapshot(self):
        bought = _bought()
        bought["parts"][0]["unit_price_cents"] = 15
        catalogues = parse_catalogues(_filaments(), bought)
        self.assertEqual(catalogues.parts["steel-pin-1.5x29.5"].unit_price_cents, 15)
        self.assertIsNone(catalogues.parts["tweezers"].unit_price_cents)
        self.assertNotIn("unit_price_cents", catalogues.parts["steel-pin-1.5x29.5"].snapshot())

    def test_a_unit_price_must_be_whole_positive_cents(self):
        for price in (0, -1, 1.5, "15", True, 1_000_001):
            with self.subTest(price=price):
                bought = _bought()
                bought["parts"][0]["unit_price_cents"] = price
                self.assertIn("unit_price_cents must be what one piece costs",
                              self._refused(_filaments(), bought))

    def test_malformed_entries_are_all_named(self):
        filaments, bought = _filaments(), _bought()
        filaments["filaments"][0]["hex"] = "navy"
        filaments["filaments"][1]["kind"] = "sparkle"
        filaments["filaments"].append(copy.deepcopy(filaments["filaments"][0]))
        bought["parts"][0]["category"] = "gadget"
        bought["parts"][1]["sizes"] = [{"what": "bead", "mm": [2], "max_mm": [3]}]
        bought["parts"][2]["pack"] = 0
        message = self._refused(filaments, bought)
        for needle in ("hex must be a lowercase #rrggbb", "kind must be opaque, translucent, glow",
                       "filaments[2].id repeats 'navy'", "category must be one of",
                       "sizes[0] must be {what, mm}", "pack must be how many come in one pack"):
            self.assertIn(needle, message)

    def test_no_filament_may_take_the_reserved_bought_part_colour(self):
        # Owner decision Q29: Bought Parts are magenta in every STEP, a colour
        # no spool may have, nor one the colour gate cannot tell from it.
        self.assertEqual(BOUGHT_PART_HEX, "#ff00ff")
        for hex_code in (BOUGHT_PART_HEX, "#fd01fe"):
            filaments = _filaments()
            filaments["filaments"][0]["hex"] = hex_code
            self.assertIn("filaments[0].hex is %s, the reserved colour of Bought Parts" % hex_code,
                          self._refused(filaments, _bought()))
        filaments = _filaments()
        filaments["filaments"][0]["hex"] = "#fa00ff"
        self.assertIn("navy", parse_catalogues(filaments, _bought()).filaments)

    def test_the_run_local_gate_holds_the_same_reserved_colour(self):
        from tests.make.test_kit_tree import kit_tree

        self.assertEqual(kit_tree.BOUGHT_PART_HEX, BOUGHT_PART_HEX)

    def test_a_catalogue_needs_its_schema_and_entries(self):
        message = self._refused({"filaments": []}, {"schema_version": 1, "parts": []})
        self.assertIn("filaments.json must be an object with schema_version 1", message)
        self.assertIn("bought-parts.json.parts must be a non-empty list", message)

    def test_load_reads_a_directory_and_refuses_a_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / FILAMENTS_FILE).write_text(json.dumps(_filaments()), encoding="utf-8")
            with self.assertRaises(ContractError) as caught:
                load_catalogues(tmp)
            self.assertIn("cannot read %s" % BOUGHT_PARTS_FILE, str(caught.exception))
            (Path(tmp) / BOUGHT_PARTS_FILE).write_text(json.dumps(_bought()), encoding="utf-8")
            self.assertIn("navy", load_catalogues(tmp).filaments)

    def test_the_packaged_seed_covers_night_charms_hall_and_is_unconfirmed(self):
        catalogues = load_catalogues()
        for name in ("navy", "oak", "dark-oak", "black", "brass", "white", "green",
                     "translucent-amber", "glow"):
            self.assertIn(name, catalogues.filaments)
        for name in ("battery-box-2aa-switch", "led-3v-warm-white", "led-3v-cool-white",
                     "steel-pin-1.5x29.5", "screw-m2x8-pan-self-tapping", "clear-jar-6x7",
                     "foam-tape", "foam-dots", "tweezers", "screwdriver"):
            self.assertIn(name, catalogues.parts)
        self.assertTrue((CATALOGUE_DIRECTORY / FILAMENTS_FILE).is_file())
        self.assertFalse(any(entry.confirmed for entry in catalogues.filaments.values()))
        self.assertFalse(any(entry.confirmed for entry in catalogues.parts.values()))

    def test_the_packaged_seed_holds_the_turtle_keycap_colours(self):
        # Owner, 2026-10-29: jade and mint added for the K4 turtle keycap.
        filaments = load_catalogues().filaments
        self.assertEqual((filaments["jade"].hex, filaments["jade"].kind), ("#3f9a85", "opaque"))
        self.assertEqual((filaments["mint"].hex, filaments["mint"].kind), ("#a3d9c3", "opaque"))

    def test_the_packaged_seed_holds_the_new_york_brick_red(self):
        # Owner, 2026-11-28: Bambu Lab PLA Basic Maroon Red 10205 for the New York kit's brick.
        filaments = load_catalogues().filaments
        self.assertEqual(
            (filaments["maroon-red"].hex, filaments["maroon-red"].kind), ("#9d2235", "opaque")
        )

    def test_the_packaged_seed_holds_the_toadstool_red(self):
        # Owner, 2026-10-30: scarlet red added for the toadstool headphone stand.
        filaments = load_catalogues().filaments
        self.assertEqual(
            (filaments["scarlet-red"].hex, filaments["scarlet-red"].kind), ("#de4343", "opaque")
        )

    def test_the_packaged_seed_holds_the_black_m2_pin_screw_unconfirmed(self):
        # Owner, 2026-11-10: a black-oxide M2 x 8 self-tapping screw pins the R28
        # lantern ring; the plain entry names no finish and stays as it is.
        parts = load_catalogues().parts
        black = parts["screw-m2x8-pan-self-tapping-black"]
        plain = parts["screw-m2x8-pan-self-tapping"]
        self.assertEqual((black.category, black.unit_price_cents), ("fastener", 1))
        self.assertIn("black oxide", black.name)
        self.assertEqual(black.sizes, plain.sizes)
        self.assertFalse(black.confirmed)
        self.assertIsNone(black.source)


    def test_the_packaged_seed_holds_the_mac_fidget_circuit_unconfirmed(self):
        # ADR 0095: cells, contacts and a switch are categories of their own,
        # and a part with leads gives its lead diameter.
        parts = load_catalogues().parts
        categories = {name: parts[name].category for name in (
            "cell-aaa", "contact-aaa-spring", "contact-aaa-plate", "contact-aaa-bridge",
            "microswitch-mini-lever", "led-5mm-amber-diffused", "resistor-75r", "wire-28awg",
            "screw-m2x6-pan", "solder", "soldering-iron")}
        self.assertEqual(categories, {
            "cell-aaa": "cell", "contact-aaa-spring": "contact", "contact-aaa-plate": "contact",
            "contact-aaa-bridge": "contact", "microswitch-mini-lever": "switch",
            "led-5mm-amber-diffused": "lamp", "resistor-75r": "other", "wire-28awg": "wire",
            "screw-m2x6-pan": "fastener", "solder": "consumable", "soldering-iron": "tool"})
        self.assertEqual(parts["microswitch-mini-lever"].lead_diameter_mm, 0.8)
        self.assertIsNone(parts["contact-aaa-bridge"].lead_diameter_mm)
        self.assertFalse(any(parts[name].confirmed for name in categories))

    def test_the_packaged_seed_holds_the_mac_night_light_unconfirmed(self):
        # Owner, 2026-10-30: the Macintosh fidget's USB-C night light. Its
        # PCBA parts are surface-mount, so none gives a lead diameter.
        catalogues = load_catalogues()
        parts = catalogues.parts
        categories = {name: parts[name].category for name in (
            "usb-c-receptacle-power", "led-2835-warm-2200k",
            "resistor-150r", "resistor-470r", "resistor-110r")}
        self.assertEqual(categories, {
            "usb-c-receptacle-power": "other", "led-2835-warm-2200k": "lamp",
            "resistor-150r": "other", "resistor-470r": "other", "resistor-110r": "other"})
        self.assertFalse(any(parts[name].confirmed for name in categories))
        self.assertTrue(all(parts[name].lead_diameter_mm is None for name in categories))
        natural = catalogues.filaments["translucent-natural"]
        self.assertEqual((natural.hex, natural.kind, natural.confirmed), ("#efe9dc", "translucent", False))

    def test_the_packaged_seed_holds_the_synthwave_lamp_leds_unconfirmed(self):
        # Owner, 2026-11-03: pink and cyan 2835 LEDs for the synthwave
        # arcade lamp, each with its real supplier entry as its source.
        parts = load_catalogues().parts
        for name, supplier in (("led-2835-pink", "LCSC C2843873"), ("led-2835-cyan", "LCSC C6533949")):
            part = parts[name]
            self.assertEqual((part.category, part.confirmed, part.lead_diameter_mm), ("lamp", False, None))
            self.assertEqual(part.model["form"], "smd-led")
            self.assertIn(supplier, part.source)
        self.assertIn("506 nm", parts["led-2835-cyan"].name)

    def test_the_packaged_seed_holds_the_palm_vase_test_tube_unconfirmed(self):
        # Owner, 2026-11-03: the R24 palm bud vase's water insert. The bore
        # is sized for an outside diameter of at most 25.5 mm, which stays an
        # assumption until a sample is measured.
        tube = load_catalogues().parts["test-tube-pp-25x150"]
        self.assertEqual((tube.category, tube.confirmed, tube.pack), ("container", False, 250))
        self.assertEqual(tube.model["form"], "cylinder")
        self.assertEqual({size["what"]: size.get("mm") or size.get("max_mm") for size in tube.sizes},
                         {"diameter": [25.5], "length": [150]})
        self.assertIn("translucent", tube.name)
        self.assertIn("https://twdtradewinds.com/product/dptt25x150/", tube.source)
        self.assertIsNone(tube.lead_diameter_mm)

    def test_every_packaged_entry_has_an_estimated_unit_price(self):
        # Owner, 2026-11-06: Vietnamese retail estimates, sourced in
        # docs/research/bought-part-prices-2026-11-06.md.
        parts = load_catalogues().parts
        unpriced = sorted(pid for pid, part in parts.items() if part.unit_price_cents is None)
        self.assertEqual(unpriced, [])

    def test_the_packaged_seed_holds_the_live_archives_hardware_unconfirmed(self):
        # The bodies the lamp, palm vase and otter primaries carry that are
        # bought, not printed, each name an entry for --bought.
        parts = load_catalogues().parts
        for pid in ("threaded-rod-m6x250", "nut-m6-iso4032", "washer-m16-iso7093-50x3",
                    "washer-m12-iso7089", "test-tube-pp-25x150"):
            self.assertFalse(parts[pid].confirmed, pid)
            self.assertGreater(parts[pid].unit_price_cents, 0, pid)
        self.assertEqual(parts["nut-m6-iso4032"].category, "fastener")

    def test_the_lead_diameter_is_the_largest_one_given(self):
        bought = _bought()
        bought["parts"][1]["sizes"].append({"what": "lead diameter", "max_mm": [0.45, 0.5]})
        parts = parse_catalogues(_filaments(), bought).parts
        self.assertEqual(parts["led-3v-warm-white"].lead_diameter_mm, 0.5)
        self.assertIsNone(parts["steel-pin-1.5x29.5"].lead_diameter_mm)


if __name__ == "__main__":
    unittest.main()


class BoughtPartModelTest(unittest.TestCase):
    """ADR 0095 amendment (2026-11-01): how a Bought Part is drawn in the
    toy's model, and when a vendor STEP may ship with it."""

    def _bought(self, **model):
        bought = _bought()
        bought["parts"][1]["sizes"] = [{"what": "bead diameter", "max_mm": [5.9]},
                                       {"what": "bead height", "max_mm": [8.7]}]
        bought["parts"][1]["model"] = model
        return bought

    def _refused(self, bought):
        with self.assertRaises(ContractError) as caught:
            parse_catalogues(_filaments(), bought)
        return str(caught.exception)

    def test_a_form_built_from_the_entrys_sizes_parses_and_snapshots(self):
        part = parse_catalogues(_filaments(), self._bought(form="radial-led")).parts["led-3v-warm-white"]
        self.assertEqual(part.model, {"form": "radial-led"})
        self.assertEqual(part.snapshot()["model"], {"form": "radial-led"})
        self.assertEqual(part.size_mm("bead height"), (8.7,))
        pin = parse_catalogues(_filaments(), _bought()).parts["steel-pin-1.5x29.5"]
        self.assertNotIn("model", pin.snapshot())

    def test_a_form_needs_its_sizes_and_must_suit_the_category(self):
        bought = self._bought(form="radial-led")
        bought["parts"][1]["sizes"] = [{"what": "bead diameter", "max_mm": [5.9]}]
        self.assertIn("form radial-led is built from a 'bead height' size", self._refused(bought))
        self.assertIn("form receptacle does not draw a lamp part", self._refused(self._bought(form="receptacle")))
        self.assertIn("model.form must be one of", self._refused(self._bought(form="blob")))
        self.assertIn("must be {form} with an optional vendor step",
                      self._refused(self._bought(form="radial-led", colour="red")))

    def test_a_vendor_step_names_its_licence_and_must_be_redistributable(self):
        step = {"file": "models/wp7113.step", "sha256": "a" * 64, "licence": "CC-BY-4.0",
                "url": "https://example.com/wp7113.step", "redistributable": True}
        part = parse_catalogues(_filaments(), self._bought(form="radial-led", step=step)).parts["led-3v-warm-white"]
        self.assertEqual(part.model["step"]["licence"], "CC-BY-4.0")
        refused = self._refused(self._bought(form="radial-led", step=dict(step, redistributable=False)))
        self.assertIn("must be redistributable", refused)
        refused = self._refused(self._bought(form="radial-led", step=dict(step, file="../x.step", licence="")))
        self.assertIn("step.file must be models/<name>.step", refused)
        self.assertIn("step.licence must name it", refused)
        self.assertIn("must be exactly {file, licence, redistributable, sha256, url}",
                      self._refused(self._bought(form="radial-led", step={"file": "models/a.step"})))

    def test_the_packaged_circuit_seeds_name_their_forms(self):
        parts = load_catalogues().parts
        expected = {"usb-c-receptacle-power": "receptacle", "microswitch-mini-lever": "lever-switch",
                    "led-5mm-amber-diffused": "radial-led", "led-2835-warm-2200k": "smd-led",
                    "resistor-150r": "chip", "resistor-75r": "axial", "wire-28awg": "wire",
                    "cell-aaa": "cylinder", "contact-aaa-plate": "plate"}
        self.assertEqual({key: parts[key].model["form"] for key in expected}, expected)
        self.assertFalse(any((part.model or {}).get("step") for part in parts.values()))
