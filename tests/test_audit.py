import doctest
import importlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ar_cuit_validation_claim_audit.audit import audit, claims, evidence, prose
from ar_cuit_validation_claim_audit.phrases import CUITVALIDATION, NOCUITVALIDATION, GENERIC_NAMES, README_PROSE_BAN

ROOT = Path(__file__).resolve().parents[1]
PREFIXES = ('20', '23', '24', '27', '30', '33', '34', '50', '51', '55')
PROBES = ('20055361682', '20267565392', '00000000000', '2005536168', '30000000007', '20000000019')
WEIGHTS = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
TERM_WORDINGS = ('cuit', 'cuit code', 'clave única de identificación tributaria', 'check digit', 'mod 11', 'weights', 'type prefix', 'taxpayer', 'cuil')
REQUIRED_SENTENCES = (
    '1. The audit reads docs prose and Python source from one root directory.',
    '2. Docs prose means the root README file plus any Markdown file under a docs path.',
    '3. Fenced code blocks are excluded from docs prose.',
    '4. Inline code counts as docs prose.',
    '5. Text is lowercased before matching.',
    '6. Contractions are expanded before matching.',
    '7. Hyphens become spaces before matching.',
    '8. Whitespace is collapsed before matching.',
    '9. Matching uses word boundaries and exact wording only.',
    '10. Longer wordings win over shorter ones.',
    '11. Alphabetical order breaks ties between equal-length wordings.',
    '12. Negative wordings are removed before positive wordings are checked.',
    '13. Source evidence comes from Python files parsed with ast.',
    '14. Source files are never executed during an audit.',
    '15. Symlinked files and directories are excluded.',
    '16. Files under fixtures, docs, or examples paths are excluded from production evidence.',
    '17. Test files are excluded from production evidence.',
    '18. Test evidence counts separately from production evidence.',
    '19. Syntax-invalid files give no evidence.',
    '20. Each evidence route must sit in one module.',
    '21. Local definitions shadow imports of the same name.',
    '22. A name bound by a with statement counts as bound.',
    '23. A plain assigned variable as a call base counts as evidence.',
    '24. An imported name that was rebound in the module does not count.',
    '25. The standard library route judges eleven-digit Argentine tax codes.',
    '26. The route compacts input before judging it.',
    '27. Compacting removes spaces and hyphens anywhere in the input.',
    '28. Compacting strips surrounding whitespace.',
    '29. Compacting never removes dots or colons.',
    '30. The length leg requires exactly eleven characters after compacting.',
    '31. The format leg requires digits only at exactly eleven characters.',
    '32. The checksum leg compares the last digit with a computed digit.',
    '33. The computed digit uses weights five, four, three, two, seven, six, five, four, three, and two.',
    '34. A remainder of one or two yields the digit nine.',
    '35. A remainder of zero yields the digit zero.',
    '36. Every ten-digit base yields some check digit.',
    '37. The all-zero code fails the library rule.',
    '38. An unknown type prefix fails on the component leg.',
    '39. The compacting route never judges anything on its own.',
    '40. The presenting route never judges anything on its own.',
    '41. The computing route never judges anything on its own.',
    '42. No birth-date extraction exists on the library module.',
    '43. No sex extraction exists on the library module.',
    '44. No masking route exists on the library module.',
    '45. No online lookup exists on the library module.',
    '46. A vat-named call judges the same code as a cuit-named call.',
    '47. A personalid-named call judges a different code.',
    '48. A plain import of the Argentine package binds the tax module.',
    '49. The audit runs offline with no network use.',
    '50. The audit writes nothing outside the requested output.',
    '51. The audit sends no telemetry.',
    '52. Exit code zero means the audit passed.',
    '53. Exit code two means findings reached the fail threshold.',
    '54. Exit code one means a usage or input-output error.',
)


class AuditTests(unittest.TestCase):
    def test_lists(self):
        for seq, n in ((CUITVALIDATION, 50), (NOCUITVALIDATION, 24), (GENERIC_NAMES, 24)):
            self.assertEqual(len(set(seq)), n)
        self.assertEqual(len(README_PROSE_BAN), 74)
        self.assertEqual(list(README_PROSE_BAN), list(CUITVALIDATION) + list(NOCUITVALIDATION))
        self.assertFalse(set(CUITVALIDATION) & set(NOCUITVALIDATION))
        self.assertFalse(set(CUITVALIDATION) & set(GENERIC_NAMES))
        self.assertFalse(set(NOCUITVALIDATION) & set(GENERIC_NAMES))
        for name in GENERIC_NAMES:
            with self.subTest(name=name):
                self.assertIn(name.replace('_', ' '), CUITVALIDATION)
        for phrase in NOCUITVALIDATION:
            with self.subTest(phrase=phrase):
                self.assertTrue(any(x in phrase for x in CUITVALIDATION))

    def test_claims(self):
        for phrase in CUITVALIDATION:
            with self.subTest(phrase=phrase):
                self.assertEqual(claims(phrase), (True, False))
        for phrase in NOCUITVALIDATION:
            with self.subTest(phrase=phrase):
                self.assertEqual(claims(phrase), (False, True))
        self.assertEqual(claims('documented ar cuit validation claim false'), (True, False))
        self.assertEqual(claims('ar cuit validation claim audit'), (True, False))
        self.assertEqual(claims('documented no ar cuit validation claim false'), (True, False))
        self.assertEqual(claims(prose('```\nvalidate cuit\n```')), (False, False))
        self.assertTrue(claims(prose('`validate cuit`'))[0])
        self.assertEqual(claims('does not validate cuit'), (False, True))
        self.assertEqual(claims("doesn't validate cuit"), (False, True))
        self.assertEqual(claims('cuit-validation'), (True, False))
        self.assertEqual(claims('cuit'), (False, False))
        self.assertEqual(claims('cuit code'), (False, False))
        self.assertEqual(claims('cuil'), (False, False))

    def test_upstream(self):
        try:
            from stdnum.ar import cuit
            from stdnum.exceptions import InvalidLength, InvalidFormat, InvalidComponent, InvalidChecksum
            from stdnum import verhoeff, damm, luhn
        except ImportError:
            self.skipTest('python-stdnum unavailable')
        valid = ('20055361682', '20267565393', '20000000001', '23000000000', '24000000007', '27000000006', '30000000007', '33000000006', '34000000002', '50000000008', '51000000004', '55000000009', '20000000019', '20000000079', '20000000060', '33333333339', '20-05536168-2', '20 05536168 2', '2005536168 2', '200 55361682', ' 20055361682', '20055361682 ', '20055361682\t', '20055361682\n', '20055361682\u00a0', '\u00a020055361682', '2005536168\u20032', '2005536168\u00a02', '2005536168\u20092', '20055361682\u2003', '20055361682\u2009', '2005536168\u20132', '2005536168\u20142', '2005536168\u22122', '2005536168\uff0d2', '\uff12\uff10\uff10\uff15\uff15\uff13\uff16\uff11\uff16\uff18\uff12')
        for v in valid:
            with self.subTest(live='valid', v=v):
                self.assertIs(cuit.is_valid(v), True)
        invalid = ('20267565392', '20055361683', '33333333333', '55555555555', '20202020202', '00000000000', '25000000003', '26000000002', '12345678901', '22222222222', '2005536168', '200553616', '200553616820', '', 'abc', '1234567890X', '2005536168X', '200.55361682', '200:55361682', '2005536168\t2', '20055361682\u200b', '20055361682\x00', '20055361682_', '20055361682+', 'AR20055361682', '\u0662\u0660\u0660\u0665\u0665\u0663\u0666\u0661\u0666\u0668\u0662')
        for v in invalid:
            with self.subTest(live='invalid', v=v):
                self.assertIs(cuit.is_valid(v), False)
        for v in (None, 20055361682, 20055361682.0, b'20055361682', 0, 1.5, True, {'a': 1}, ['20055361682', 'x'], [1, 2, 3]):
            with self.subTest(live='nonstring', v=str(v)):
                self.assertIs(cuit.is_valid(v), False)
        for v in (['20055361682'], ('20055361682',), {'20055361682'}, {'20055361682': 1}, ['20-05536168-2'], ['2', '0', '0', '5', '5', '3', '6', '1', '6', '8', '2']):
            with self.subTest(live='container', v=str(v)):
                self.assertIs(cuit.is_valid(v), True)
        for v, want in (('20055361682', '20055361682'), ('20267565393', '20267565393'), ('20000000001', '20000000001'), ('23000000000', '23000000000'), ('24000000007', '24000000007'), ('27000000006', '27000000006'), ('30000000007', '30000000007'), ('33000000006', '33000000006'), ('34000000002', '34000000002'), ('50000000008', '50000000008'), ('51000000004', '51000000004'), ('55000000009', '55000000009'), ('20000000019', '20000000019'), ('20000000079', '20000000079'), ('20000000060', '20000000060'), ('33333333339', '33333333339'), ('20-05536168-2', '20055361682'), ('20 05536168 2', '20055361682'), ('2005536168 2', '20055361682'), ('200 55361682', '20055361682'), (' 20055361682', '20055361682'), ('20055361682 ', '20055361682'), (' 20055361682 ', '20055361682'), ('20055361682\t', '20055361682'), ('20055361682\n', '20055361682'), ('20055361682\u00a0', '20055361682'), ('2005536168\u20132', '20055361682'), ('2005536168\u00a02', '20055361682'), ('\uff12\uff10\uff10\uff15\uff15\uff13\uff16\uff11\uff16\uff18\uff12', '20055361682'), (['20055361682'], '20055361682'), (('20055361682',), '20055361682'), ({'20055361682'}, '20055361682'), ({'20055361682': 1}, '20055361682'), (['2', '0', '0', '5', '5', '3', '6', '1', '6', '8', '2'], '20055361682'), (['20-05536168-2'], '20055361682')):
            with self.subTest(live='validate-return', v=str(v)):
                self.assertEqual(cuit.validate(v), want)
        for exc, values in ((InvalidChecksum, ('20267565392', '20055361683', '33333333333', '55555555555', '20202020202')), (InvalidLength, ('2005536168', '200553616', '200553616820', '', 'abc', '200.55361682', '200:55361682', '2005536168\t2', '20055361682\u200b', '20055361682\x00', '20055361682_', '20055361682+', 'AR20055361682', ['20055361682', 'x'], {'a': 1})), (InvalidFormat, ('1234567890X', '2005536168X', '\u0662\u0660\u0660\u0665\u0665\u0663\u0666\u0661\u0666\u0668\u0662', None, 20055361682, 20055361682.0, 0, 1.5, True, b'20055361682', [1, 2, 3])), (InvalidComponent, ('12345678901', '00000000000', '25000000003', '26000000002', '10000000000', '19000000000', '12000000000', '22222222222', '11111111111'))):
            for v in values:
                with self.subTest(live='exception', v=str(v)):
                    with self.assertRaises(exc) as cm:
                        cuit.validate(v)
                    self.assertIs(type(cm.exception), exc)
        for v, want in (('20055361682', '20055361682'), (' 20055361682 ', '20055361682'), ('\t20055361682\n', '20055361682'), ('20-05536168-2', '20055361682'), ('20 05536168 2', '20055361682'), ('2005536168 2', '20055361682'), ('200 55361682', '20055361682'), ('2005536168\u20132', '20055361682'), ('2005536168\u22122', '20055361682'), ('2005536168\u00a02', '20055361682'), ('2005536168\u20032', '20055361682'), ('200.55361682', '200.55361682'), ('200:55361682', '200:55361682'), ('20267565392', '20267565392'), ('AR20055361682', 'AR20055361682'), ('', ''), ('\uff12\uff10\uff10\uff15\uff15\uff13\uff16\uff11\uff16\uff18\uff12', '20055361682')):
            with self.subTest(live='compact', v=v):
                self.assertEqual(cuit.compact(v), want)
        with self.subTest(live='compact-none'):
            with self.assertRaises(InvalidFormat) as cm:
                cuit.compact(None)
            self.assertIs(type(cm.exception), InvalidFormat)
        for v, want in (('20055361682', '20-05536168-2'), (' 20055361682 ', '20-05536168-2'), ('20267565392', '20-26756539-2'), ('', '--'), ('123', '12-3-'), ('2005536168', '20-05536168-'), ('123456789012', '12-34567890-12'), ('2005536168 2', '20-05536168-2'), ('20-05536168-2', '20-05536168-2'), ('\uff12\uff10\uff10\uff15\uff15\uff13\uff16\uff11\uff16\uff18\uff12', '20-05536168-2')):
            with self.subTest(live='format', v=v):
                self.assertEqual(cuit.format(v), want)
        with self.subTest(live='format-not-compact'):
            self.assertIsNot(cuit.format, cuit.compact)
        with self.subTest(live='format-none'):
            with self.assertRaises(InvalidFormat) as cm:
                cuit.format(None)
            self.assertIs(type(cm.exception), InvalidFormat)
        for v, want in (('2005536168', '2'), ('2026756539', '3'), ('2000000000', '1'), ('2000000001', '9'), ('2000000007', '9'), ('2000000006', '0'), ('3333333333', '9'), ('2300000000', '0'), ('2400000000', '7'), ('2700000000', '6'), ('3000000000', '7'), ('3300000000', '6'), ('3400000000', '2'), ('5000000000', '8'), ('5100000000', '4'), ('5500000000', '9'), ('123', '0'), ('20055361682', '2'), ('', '0')):
            with self.subTest(live='calc', v=v):
                self.assertEqual(cuit.calc_check_digit(v), want)
        with self.subTest(live='calc-value-error'):
            with self.assertRaises(ValueError) as cm:
                cuit.calc_check_digit('abc')
            self.assertIs(type(cm.exception), ValueError)
        with self.subTest(live='calc-type-error'):
            with self.assertRaises(TypeError) as cm:
                cuit.calc_check_digit(None)
            self.assertIs(type(cm.exception), TypeError)
        with self.subTest(live='calc-present'):
            self.assertTrue(hasattr(cuit, 'calc_check_digit'))
        for name in ('get_birth_date', 'get_gender', 'checksum', 'mask', 'split', 'to_isin', 'from_isin', 'get_check_digit', 'calc_check_digits'):
            with self.subTest(live='absent', name=name):
                self.assertFalse(hasattr(cuit, name))
        with self.subTest(live='doctests'):
            result = doctest.testmod(cuit, optionflags=doctest.IGNORE_EXCEPTION_DETAIL)
            self.assertEqual((result.failed, result.attempted), (0, 3))
        rng = random.Random(349)
        codes = []
        remainders = {0: 0, 1: 0, 2: 0}
        for _ in range(500):
            base = rng.choice(PREFIXES) + ''.join(rng.choice('0123456789') for _ in range(8))
            check = sum(w * int(n) for w, n in zip(WEIGHTS, base)) % 11
            if check in remainders:
                remainders[check] += 1
            codes.append(base + cuit.calc_check_digit(base))
        with self.subTest(live='seeded-complete'):
            self.assertEqual(sum(1 for c in codes if cuit.is_valid(c)), 500)
        with self.subTest(live='seeded-digits'):
            self.assertEqual(len(set(c[-1] for c in codes)), 10)
        with self.subTest(live='seeded-remainders'):
            self.assertEqual((remainders[1], remainders[2], remainders[0]), (42, 53, 52))
        with self.subTest(live='seeded-verhoeff'):
            self.assertEqual(sum(1 for c in codes if verhoeff.is_valid(c)), 45)
        with self.subTest(live='seeded-damm'):
            self.assertEqual(sum(1 for c in codes if damm.is_valid(c)), 46)
        with self.subTest(live='seeded-luhn'):
            self.assertEqual(sum(1 for c in codes if luhn.is_valid(c)), 53)
        rng = random.Random(349)
        spread = {}
        for _ in range(20000):
            base = rng.choice(PREFIXES) + ''.join(rng.choice('0123456789') for _ in range(8))
            digit = cuit.calc_check_digit(base)
            spread[digit] = spread.get(digit, 0) + 1
        with self.subTest(live='spread-nine'):
            self.assertEqual(spread['9'], 3584)
        with self.subTest(live='spread-others'):
            for digit in '012345678':
                self.assertTrue(1698 <= spread[digit] <= 1903)

    def test_evidence(self):
        for source in ('from stdnum.ar.cuit import validate\nvalidate(x)', 'from stdnum.ar.cuit import is_valid\nis_valid(x)', 'from stdnum.ar.cuit import validate as v\nv(x)', 'import stdnum.ar.cuit as x\nx.validate(y)', 'import stdnum.ar.cuit as x\nx.is_valid(y)', 'from stdnum.ar import cuit\ncuit.validate(x)', 'from stdnum.ar import cuit\ncuit.is_valid(x)', 'import stdnum.ar.cuit\nstdnum.ar.cuit.validate(x)', 'import stdnum.ar.cuit\nstdnum.ar.cuit.is_valid(x)', 'import stdnum\nstdnum.ar.cuit.validate(x)', 'import stdnum.ar\nstdnum.ar.cuit.validate(x)', 'import stdnum\nstdnum.ar.cuit.is_valid(x)', 'import stdnum.ar\nstdnum.ar.vat.validate(x)', 'import stdnum\nstdnum.ar.vat.validate(x)', 'from stdnum.ar import vat\nvat.validate(x)', 'from stdnum.ar import vat\nvat.is_valid(x)', 'checker = object()\nchecker.validate_cuit(x)'):
            with self.subTest(source=source):
                self.assertTrue(evidence(source))
        for name in GENERIC_NAMES:
            for src in ('obj.' + name + '(x)', 'from foo import ' + name + ' as f\nf(x)'):
                with self.subTest(src=src):
                    self.assertTrue(evidence(src))
        for source in ('validate(x)', 'x.validate(x)', 'from stdnum.ar import personalid\npersonalid.validate(x)', 'from stdnum.ar import personalid\npersonalid.is_valid(x)', 'from stdnum.ar import dni\ndni.validate(x)', 'from stdnum.ar import cbu\ncbu.validate(x)', 'from stdnum.ar import cuit\ncuit.compact(x)', 'from stdnum.ar import cuit\ncuit.format(x)', 'from stdnum.ar import cuit\ncuit.calc_check_digit(x)', 'from stdnum.ar import cuit\ncuit.get_birth_date(x)', 'from stdnum.ar import cuit\ncuit.mask(x)', 'from stdnum.ar.cuit import validate\ndef validate(x): pass\nvalidate(x)', 'from stdnum.ar.cuit import validate\nvalidate = lambda v: v\nvalidate(x)', 'from stdnum.ar.cuit import validate\nwith open("f") as validate:\n    validate(x)', 'from stdnum.ar import cuit\ncuit = object()\ncuit.validate(x)', 'from stdnum.ar import cuit\nclass K:\n    def validate(self, v): pass\ncuit.validate(x)', 'from stdnum.ar.cuit import validate'):
            with self.subTest(source=source):
                self.assertFalse(evidence(source))
        try:
            import stdnum.ar as ar
        except ImportError:
            return
        with self.subTest(live='vat-is-cuit'):
            self.assertIs(ar.vat, ar.cuit)
        with self.subTest(live='personalid-is-dni'):
            self.assertIs(ar.personalid, ar.dni)
        with self.subTest(live='ar-binds-cuit'):
            self.assertTrue(hasattr(ar, 'cuit'))
        with self.subTest(live='ar-binds-dni'):
            self.assertTrue(hasattr(ar, 'dni'))
        with self.subTest(live='ar-no-cbu'):
            self.assertFalse(hasattr(ar, 'cbu'))
        with self.subTest(live='no-cuil-import'):
            with self.assertRaises(ImportError):
                exec('from stdnum.ar import cuil')
        with self.subTest(live='no-cuil-module'):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module('stdnum.ar.cuil')
        with self.subTest(live='no-vat-module'):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module('stdnum.ar.vat')
        for code, want in (('import stdnum.ar; print(hasattr(stdnum.ar, "cuit"))', 'True'), ('import stdnum; print(hasattr(stdnum, "ar"))', 'False')):
            with self.subTest(live='fresh', code=code):
                proc = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
                self.assertEqual(proc.stdout.strip(), want)

    def test_not_evidence(self):
        for source in ('from stdnum.ar import cuit\ncuit.compact(x)', 'from stdnum.ar import cuit\ncuit.format(x)', 'from stdnum.ar import cuit\ncuit.calc_check_digit(x)', 'from stdnum.ar import vat\nvat.compact(x)', 'from stdnum.ar import vat\nvat.format(x)', 'from stdnum.ar import vat\nvat.calc_check_digit(x)', 'from stdnum.fi import hetu\nhetu._calc_checksum(x)', 'from stdnum.de import idnr\nidnr.calc_check_digit(x)', 'from stdnum.ua import edrpou\nedrpou.calc_check_digit(x)', 'from stdnum.no import fodselsnummer\nfodselsnummer.get_birth_date(x)', 'from stdnum.no import fodselsnummer\nfodselsnummer.get_gender(x)', 'import validators\nvalidators.cuit(x)', 'import validators\nvalidators.is_cuit(x)', 'import idutils\nidutils.is_pmid(x)', 'import idutils\nidutils.is_viaf(x)', 'import idutils\nidutils.is_ean(x)', 'import idutils\nidutils.is_ean8(x)', 'import idutils\nidutils.is_issn(x)', 'import idutils\nidutils.is_gnd(x)', 'import idutils\nidutils.is_handle(x)', 'import idutils\nidutils.is_rfc3987_iri(x)', 'import idutils\nidutils.is_email(x)', 'import idutils\nidutils.is_url(x)', 'import idutils\nidutils.is_urn(x)', 'import idutils\nidutils.is_lsid(x)', 'import stdnum.isin as x\nx.from_natid(v)', 'import validators\nvalidators.isin(x)', 'import stdnum.pl.pesel\nstdnum.pl.pesel.validate(x)', 'import stdnum.fr.siren\nstdnum.fr.siren.validate(x)', 'import stdnum.nl.bsn\nstdnum.nl.bsn.validate(x)', 'import stdnum.es.dni\nstdnum.es.dni.validate(x)', 'import stdnum.isni\nstdnum.isni.validate(x)', 'import stdnum.cn.ric\nstdnum.cn.ric.validate(x)', 'import re\nre.match(x, y)', 'import re\nre.search(x, y)', 'import re\nre.fullmatch(x, y)', 'import subprocess\nsubprocess.run(["x"])', '# from stdnum.ar.cuit import validate\n# validate(x)', '"from stdnum.ar.cuit import validate; validate(x)"', 'if !!!'):
            with self.subTest(source=source):
                self.assertFalse(evidence(source))
        for mod in ('ar.personalid', 'ar.dni', 'ar.cbu', 'fi.hetu', 'de.idnr', 'hr.oib', 'dk.cvr', 'ua.edrpou', 'no.mva', 'no.kontonr', 'no.orgnr', 'co.nit', 'do.cedula', 'gs1_128', 'gt.nit', 'kr.brn', 'pe.ruc', 'pt.cc', 'luhn', 'verhoeff', 'damm', 'iso7064.mod_11_10', 'iso7064.mod_11_2'):
            for method in ('validate', 'is_valid'):
                with self.subTest(mod=mod, method=method):
                    self.assertFalse(evidence('import stdnum.' + mod + '\nstdnum.' + mod + '.' + method + '(x)'))
        try:
            from stdnum.ar import dni, cbu
            stdnum_ok = True
        except ImportError:
            stdnum_ok = False
        if stdnum_ok:
            with self.subTest(live='dni-valid-cuit'):
                self.assertIs(dni.is_valid('20055361682'), False)
            with self.subTest(live='dni-short'):
                self.assertIs(dni.is_valid('2005536168'), False)
            with self.subTest(live='dni-eight'):
                self.assertIs(dni.is_valid('20055361'), True)
            for probe in ('20055361682', '20267565392', '00000000000', '2005536168'):
                with self.subTest(live='cbu', probe=probe):
                    self.assertIs(cbu.is_valid(probe), False)
            for mod in ('fi.hetu', 'de.idnr', 'hr.oib', 'ua.edrpou'):
                for probe in ('20055361682', '2005536168'):
                    with self.subTest(live='sibling-false', mod=mod, probe=probe):
                        self.assertIs(importlib.import_module('stdnum.' + mod).is_valid(probe), False)
            with self.subTest(live='cvr-false'):
                self.assertIs(importlib.import_module('stdnum.dk.cvr').is_valid('20055361682'), False)
            from stdnum import verhoeff, damm, luhn
            for mod, name in ((verhoeff, 'verhoeff'), (damm, 'damm'), (luhn, 'luhn')):
                with self.subTest(live='algorithm', name=name):
                    self.assertIs(mod.is_valid('20055361682'), False)
            groups = {'valid': ('20055361682', ('de.stnr', 'li.peid', 'no.kontonr', 'pe.ruc')), 'wrong': ('20267565392', ('de.stnr', 'hr.oib', 'iso7064.mod_11_10', 'iso7064.mod_11_2', 'li.peid')), 'zero': ('00000000000', ('co.nit', 'damm', 'de.stnr', 'do.cedula', 'gs1_128', 'luhn', 'no.kontonr', 'pt.cc')), 'short': ('2005536168', ('de.stnr', 'iso7064.mod_11_10', 'kr.brn', 'li.peid')), 'type30': ('30000000007', ('damm', 'de.stnr', 'do.cedula', 'li.peid', 'luhn', 'no.kontonr', 'pt.cc')), 'rem1': ('20000000019', ('de.stnr', 'gs1_128', 'gt.nit', 'li.peid'))}
            for label, (probe, mods) in groups.items():
                for mod in mods:
                    with self.subTest(live='sibling', label=label, mod=mod):
                        self.assertIs(importlib.import_module('stdnum.' + mod).is_valid(probe), True)
            with self.subTest(live='stnr-all'):
                stnr = importlib.import_module('stdnum.de.stnr')
                self.assertEqual([stnr.is_valid(p) for p in PROBES], [True] * 6)
            with self.subTest(live='peid-five'):
                peid = importlib.import_module('stdnum.li.peid')
                self.assertEqual([peid.is_valid(p) for p in PROBES], [True, True, False, True, True, True])
            with self.subTest(live='gs1-two'):
                gs1 = importlib.import_module('stdnum.gs1_128')
                self.assertEqual([gs1.is_valid(p) for p in PROBES], [False, False, True, False, False, True])
        try:
            import validators
            validators_ok = True
        except ImportError:
            validators_ok = False
        if validators_ok:
            for name in ('cuit', 'ar_cuit', 'argentinian_cuit', 'cuit_ar', 'argentina_cuit', 'cuil', 'ar_cuil', 'cuil_ar', 'ar', 'argentinian', 'argentina', 'argentina_cuit_number'):
                with self.subTest(live='validators-absent', name=name):
                    self.assertFalse(hasattr(validators, name))
            with self.subTest(live='validators-no-cuit-attr'):
                self.assertEqual([a for a in dir(validators) if 'cuit' in a or 'cuil' in a or 'argent' in a], [])
        try:
            import idutils
            idutils_ok = True
        except ImportError:
            idutils_ok = False
        if idutils_ok:
            for probe in ('20055361682', '20267565392', '00000000000', '2005536168'):
                with self.subTest(live='is-pmid', probe=probe):
                    self.assertTrue(idutils.is_pmid(probe))
                with self.subTest(live='detect-pmid', probe=probe):
                    self.assertEqual(idutils.detect_identifier_schemes(probe), ['pmid'])
                for name in ('is_viaf', 'is_ean', 'is_ean8', 'is_issn', 'is_gnd'):
                    with self.subTest(live='idutils-false', probe=probe, name=name):
                        self.assertFalse(getattr(idutils, name)(probe))

    def test_cli(self):
        def run(*args, **kwargs):
            return subprocess.run([sys.executable, '-m', 'ar_cuit_validation_claim_audit', *args], cwd=str(ROOT), capture_output=True, text=True, **kwargs)
        self.assertEqual(run('--version').stdout.strip(), '0.1.0')
        self.assertEqual(run('--version').returncode, 0)
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env['PYTHONPATH'] = str(ROOT)
            proc = subprocess.run([sys.executable, '-m', 'ar_cuit_validation_claim_audit', '--version'], cwd=tmp, capture_output=True, text=True, env=env)
            self.assertEqual(proc.stdout.strip(), '0.1.0')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'README.md').write_text('cuit validation')
            result = run('audit', tmp, '--json')
            self.assertEqual(result.returncode, 2)
            payload = json.loads(result.stdout)
            self.assertEqual(set(payload), {'findings', 'production_evidence', 'test_evidence', 'documents', 'source_files'})
            self.assertEqual(set(payload['findings'][0]), {'id', 'severity', 'message'})
            self.assertEqual(payload['findings'][0]['id'], 'documented-ar-cuit-validation-claim-false')
            self.assertEqual(payload['findings'][0]['severity'], 'HIGH')
            self.assertIs(payload['production_evidence'], False)
            self.assertIs(payload['test_evidence'], False)
            out = run('audit', tmp, '--verbose')
            self.assertEqual(out.returncode, 2)
            self.assertIn('Documents: 1; Python files: 0', out.stdout)
            self.assertEqual(run('audit', tmp, '--fail-on', 'MEDIUM').returncode, 1)
            (root / 'README.md').write_text('no cuit validation')
            (root / 'main.py').write_text('from stdnum.ar.cuit import validate\nvalidate(x)')
            result = run('audit', tmp, '--json')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)['findings'][0]['id'], 'documented-no-ar-cuit-validation-claim-false')
            self.assertEqual(json.loads(result.stdout)['findings'][0]['severity'], 'HIGH')
            self.assertEqual(run('audit', tmp, '--ignore', 'README.md').returncode, 0)
            (root / 'README.md').write_text('cuit validation')
            result = run('audit', tmp, '--ignore', 'main.py', '--json')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)['findings'][0]['id'], 'documented-ar-cuit-validation-claim-false')
            (root / 'README.md').write_text('no cuit validation')
            (root / 'main.py').unlink()
            for text in ('documented-ar-cuit-validation-claim-false', 'ar-cuit-validation-claim-audit', 'documented-no-ar-cuit-validation-claim-false'):
                with self.subTest(text=text):
                    (root / 'README.md').write_text(text)
                    result = run('audit', tmp, '--json')
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(json.loads(result.stdout)['findings'][0]['id'], 'documented-ar-cuit-validation-claim-false')
            (root / 'README.md').write_text('cuit validation')
            (root / 'a.py').write_text('from stdnum.ar.cuit import validate\n')
            (root / 'b.py').write_text('validate(x)\n')
            result = run('audit', tmp, '--json')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)['findings'][0]['id'], 'documented-ar-cuit-validation-claim-false')
            self.assertEqual(json.loads(result.stdout)['findings'][0]['severity'], 'HIGH')
            (root / 'a.py').unlink()
            (root / 'b.py').unlink()
            (root / 'docs').mkdir()
            (root / 'docs' / 'a.md').write_text('cuit validation')
            (root / 'README.md').write_text('nothing here')
            self.assertEqual(run('audit', tmp).returncode, 2)
            self.assertEqual(run('audit', tmp, '--ignore', 'docs', '--ignore', 'unused').returncode, 0)
            (root / 'tests').mkdir()
            (root / 'tests' / 'test_impl.py').write_text('from stdnum.ar.cuit import validate\nvalidate(x)')
            result = run('audit', tmp, '--json')
            self.assertEqual(json.loads(result.stdout)['findings'][0]['severity'], 'MEDIUM')
            self.assertEqual(json.loads(result.stdout)['findings'][0]['id'], 'documented-ar-cuit-validation-claim-false')
            self.assertEqual(run('audit', tmp).returncode, 0)
            self.assertEqual(run('audit', tmp, '--fail-on', 'medium').returncode, 2)
            (root / 'tests' / 'test_impl.py').unlink()
            (root / 'docs' / 'a.md').unlink()
            result = run('audit', tmp)
            self.assertEqual((result.returncode, result.stdout.strip()), (0, 'PASS'))
            (root / 'README.md').write_text('cuit validation')
            self.assertEqual(run('audit', tmp).returncode, 2)
            (root / 'README.md').write_text('no cuit validation')
            self.assertEqual(run('audit', tmp).returncode, 0)
        with self.assertRaises(OSError):
            audit('/nonexistent-r349-path')
        with self.assertRaises(OSError):
            audit(ROOT / 'README.md')
        self.assertEqual(run('audit', '/nonexistent-r349-path').returncode, 1)
        self.assertEqual(audit(ROOT)['findings'], [])
        self.assertEqual(run('audit', str(ROOT)).returncode, 0)
        readme = (ROOT / 'README.md').read_text()
        for paragraph in re.split(r'\n\s*\n', prose(readme)):
            with self.subTest(paragraph=paragraph[:40]):
                self.assertEqual(claims(paragraph), (False, False))
        lines = readme.splitlines()
        in_fence = False
        for line in lines:
            if line.strip().startswith('```'):
                in_fence = not in_fence
                continue
            if not in_fence:
                for needle in ('ar-cuit-validation-claim-audit', 'documented-ar-cuit-validation-claim-false', 'documented-no-ar-cuit-validation-claim-false'):
                    with self.subTest(line=line[:40], needle=needle):
                        self.assertNotIn(needle, line)
        self.assertNotIn('the phrase', readme)
        self.assertNotIn('a tool that', readme)
        for sentence in REQUIRED_SENTENCES:
            with self.subTest(sentence=sentence[:40]):
                self.assertIn(sentence, lines)
        blocks = []
        i = 0
        while i < len(lines):
            if lines[i].strip() == '```':
                j = i + 1
                content = []
                while j < len(lines) and lines[j].strip() != '```':
                    content.append(lines[j])
                    j += 1
                k = j + 1
                while k < len(lines) and not lines[k].strip():
                    k += 1
                blocks.append((content, lines[k] if k < len(lines) else ''))
                i = j + 1
            else:
                i += 1
        wording_blocks = [b for b in blocks if len(b[0]) == 1 and (b[0][0] in CUITVALIDATION or b[0][0] in TERM_WORDINGS)]
        self.assertEqual(len(wording_blocks), 29)
        for content, follower in wording_blocks:
            with self.subTest(wording=content[0]):
                self.assertTrue(follower.startswith('The bare wording above') or follower.startswith('The wording above'))
        self.assertIn('NO-span removal: the wording below yields NOCUITVALIDATION only, never CUITVALIDATION:', lines)
        idx = lines.index('NO-span removal: the wording below yields NOCUITVALIDATION only, never CUITVALIDATION:')
        self.assertEqual(lines[idx + 1], '```')
        self.assertEqual(lines[idx + 2], 'does not validate cuit')
        self.assertEqual(lines[idx + 3], '```')
        neighbours = [line for line in lines if line.startswith('  - ')]
        self.assertEqual(len(neighbours), 192)
        for spot in ('  - checking whether an 11-digit German tax number string is well-formed (the idnr family — an IdNr is an 11-digit German tax number with a repeat rule and a single ISO 7064 MOD 11,10 check digit and no date leg, and judging one says nothing about an cuit; the R345 family)', '  - checking whether an 8-digit Ukrainian company code string is well-formed (the EDRPOU-validation family — an EDRPOU code has a mod-11 weighted check digit under a different weight rule, and judging one says nothing about a cuit; the R348 family)', '  - checking whether a string is a well-formed bare decimal integer string (the pmid family — is_pmid matches any all-digit string, so a bare PMID call accepts any all-digit cuit without judging anything about it)', '  - checking whether a string passes the Verhoeff check on its own (the verhoeff family — Verhoeff is a check-digit algorithm, not an identifier judgement, and it rejects the docstring example \'20055361682\' and passes 45 of 500 generated well-formed examples, so a bare algorithm pass says nothing about an cuit)'):
            with self.subTest(spot=spot[:40]):
                self.assertIn(spot, neighbours)


if __name__ == '__main__':
    unittest.main()
