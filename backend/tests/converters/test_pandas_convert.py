from converters.pandas_convert import PandasConverter


def test_csv_to_html_preserves_accented_and_non_latin_characters(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("product,name\nCafé,東京\n", encoding="utf-8")

    converter = PandasConverter(str(source), str(tmp_path), "csv", "html")
    (output,) = converter.convert()

    html = open(output, encoding="utf-8").read()

    assert "Café" in html
    assert "東京" in html
