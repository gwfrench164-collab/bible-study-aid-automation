import unittest
from scripture_references import extract_references
from build_scripture_index import parse_reference, BOOK_ORDER

class ScriptureTests(unittest.TestCase):
    def test_aliases_and_ranges(self):
        self.assertEqual(extract_references('Rom. 8:28–30; Ps 23; Psalm 23; I John 2:1; Jude 3'),
          ['1 John 2:1','Jude 1:3','Psalms 23','Romans 8:28-30'])
    def test_search_uses_the_same_canonical_references(self):
        from query_bible_study import extract_query_reference
        self.assertEqual(extract_query_reference('Jude 3'), 'Jude 1:3')
        self.assertEqual(extract_query_reference('I John 2:1'), '1 John 2:1')
        self.assertIsNone(extract_query_reference('John 99'))

    def test_invalid_and_multiword(self):
        self.assertEqual(extract_references('John 99; Romans 8:0; Rom 8:30-26; the numbers 3 and 4'),[])
        self.assertEqual(parse_reference('Song of Solomon 2:1')[:3],(BOOK_ORDER['Song of Solomon'],2,1))


class StrictDocumentReferenceTests(unittest.TestCase):
    """Reference detection inside documents must not invent citations."""

    FALSE_POSITIVES = [
        "see re 3 and ex 5 pages", "Act 2, scene 7", "a discussion of act 2 of the play",
        "you're 1 a.m. text message", "the est 5 count", "col 2 of the table", "pro 3:1 con",
        "Dan 3 people", "ex 15:22", "the numbers 3 and 4", "John 99", "mark 5 times",
    ]

    def test_false_positives_are_rejected(self):
        for text in self.FALSE_POSITIVES:
            self.assertEqual(extract_references(text), [], text)

    def test_real_short_citations_survive(self):
        self.assertEqual(extract_references("Re 12:9; Le 23:27; Ex 15:22"),
                         ["Exodus 15:22", "Leviticus 23:27", "Revelation 12:9"])
        self.assertEqual(extract_references("see ex. 15:22"), ["Exodus 15:22"])
        self.assertEqual(extract_references("Col. 3:1 and Eph 2:8"), ["Colossians 3:1", "Ephesians 2:8"])

    def test_verse_lists_and_cross_chapter_ranges(self):
        self.assertEqual(extract_references("John 3:16, 18"), ["John 3:16", "John 3:18"])
        self.assertEqual(extract_references("John 3:16, 18-20; Rom 8:1"),
                         ["John 3:16", "John 3:18-20", "Romans 8:1"])
        self.assertEqual(extract_references("Rom 8:28–9:3"), ["Romans 8:28", "Romans 9:3"])
        self.assertEqual(extract_references("Rom 9:3-8:28"), [])  # backwards range is not a reference

    def test_a_number_after_a_comma_is_not_a_verse_unless_the_list_ends(self):
        self.assertEqual(extract_references("John 3:16, 18 people came"), ["John 3:16"])
        self.assertEqual(extract_references("Acts 2:1, 3 were there"), ["Acts 2:1"])

    def test_typed_searches_stay_forgiving(self):
        self.assertEqual(extract_references("ex 5", mode="query"), ["Exodus 5"])
        from query_bible_study import extract_query_reference
        self.assertEqual(extract_query_reference("ex 5"), "Exodus 5")
        self.assertEqual(extract_query_reference("re 12:9"), "Revelation 12:9")
