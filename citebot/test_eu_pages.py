import unittest

from citebot.ingest import eu_cellar


class PageTest(unittest.TestCase):
    def test_an_empty_div_does_not_let_an_article_run_on(self) -> None:
        html = ('<div id="a"><div class="centered"><div/><div class="x" /></div><p>one</p></div>'
                '<div id="b"><p>two</p></div>')
        self.assertEqual(eu_cellar._text(eu_cellar._element(html, 0)), "one")

    def test_a_formula_published_as_a_picture_is_marked(self) -> None:
        text = eu_cellar._text('<p>as follows:</p><p><img src="data:image/jpg;base64,AA/BB==" alt="image"/></p><p>where:</p>')
        self.assertEqual(text, "as follows: [formula or figure not shown: see the official text] where:")

    def test_cells_and_rows_of_a_data_table_stay_apart_but_list_layout_does_not_change(self) -> None:
        table = ('<table border="1"><tbody><tr><td><p>step</p></td> <td><p>1</p></td></tr>'
                 '<tr><td><p>weight</p></td><td><p>20 %</p></td></tr></tbody></table>')
        self.assertEqual(eu_cellar._text(table), "step | 1 ‖ weight | 20 %")
        self.assertEqual(eu_cellar._text(table.replace('border="1"', 'border="0"')), "step 1 weight 20 %")


if __name__ == "__main__":
    unittest.main()
