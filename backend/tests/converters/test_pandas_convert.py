import configparser

from converters.pandas_convert import PandasConverter


def test_csv_to_html_preserves_accented_and_non_latin_characters(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("product,name\nCafé,東京\n", encoding="utf-8")

    converter = PandasConverter(str(source), str(tmp_path), "csv", "html")
    (output,) = converter.convert()

    html = open(output, encoding="utf-8").read()

    assert "Café" in html
    assert "東京" in html
    assert '<meta charset="utf-8">' in html


def test_csv_to_html_to_csv_round_trip_preserves_non_ascii_characters(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("product,name\nCafé,東京\n", encoding="utf-8")

    html_dir = tmp_path / "html_out"
    html_dir.mkdir()
    (html_output,) = PandasConverter(str(source), str(html_dir), "csv", "html").convert()

    csv_dir = tmp_path / "csv_out"
    csv_dir.mkdir()
    (csv_output,) = PandasConverter(html_output, str(csv_dir), "html", "csv").convert()

    csv_text = open(csv_output, encoding="utf-8").read()

    assert "Café" in csv_text
    assert "東京" in csv_text


def test_ini_preserves_values_for_unnamed_and_delimited_columns(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("name,,a:b,a=b,a%3ab\nAda,42,one,two,three\n", encoding="utf-8")

    (output,) = PandasConverter(str(source), str(tmp_path), "csv", "ini").convert()

    config = configparser.ConfigParser()
    config.read(output, encoding="utf-8")
    assert dict(config["data"]) == {
        "name_0": "Ada",
        "unnamed%3a 1_0": "42",
        "a%3ab_0": "one",
        "a%3db_0": "two",
        "a%253ab_0": "three",
    }


def test_ini_escapes_explicit_keys_without_changing_values(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("section,key,value\nserver,[address],host:80\nserver,a=b,x=y\n", encoding="utf-8")

    (output,) = PandasConverter(str(source), str(tmp_path), "csv", "ini").convert()

    config = configparser.ConfigParser()
    config.read(output, encoding="utf-8")
    assert dict(config["server"]) == {"%5baddress]": "host:80", "a%3db": "x=y"}
