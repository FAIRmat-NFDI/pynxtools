# Write a file parser for your plugin

!!! info
    This guide shows the steps to write a parser for one file format and to call it from your reader. How file parsers work, what a `FileProbe` offers and how `ParsedData` looks up metadata is explained in [Learn > pynxtools > File parsers](../../learn/pynxtools/file-parsers.md).

    You need a reader plugin to start from, see [How-tos > pynxtools > Build your own pynxtools plugin]. Step 3 uses a reader based on the `MultiFormatReader`, see [How-tos > pynxtools > Use the MultiFormatReader]

The example parser reads text files that start with a line like `SPECTRUM 1.2`, followed by one number per line.

## 1. Write the parser

You build the parser in small steps: first an empty class, then you fill in its attributes and methods one by one. The full class is shown at the end.

### Start with an empty parser

Subclass `FileParser`. The class attributes say which files the parser reads, and three methods do the work: `matches_file` recognizes the format, `detect_version` reads the format version, and `_parse` reads the file. For now, they return nothing useful:

```python title="parser.py"
import numpy as np

from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData


class SpectrumTextParser(FileParser):
    supported_file_extensions = ()
    supported_versions = ()
    supported_vendor = None

    @classmethod
    def matches_file(cls, probe):
        return False

    @classmethod
    def detect_version(cls, probe):
        return None

    def _parse(self, probe, **options):
        return {}
```

`matches_file` and `detect_version` must be class methods that take a `FileProbe`, because they run before the parser is created. A mistake there raises a `TypeError` as soon as the plugin is imported.

### Say which files it reads

Set the file extensions, the versions of the format the parser supports, and the vendor:

```python title="parser.py"
class SpectrumTextParser(FileParser):
    supported_file_extensions = (".txt", ".dat")
    supported_versions = (((1, 0), (2, 0)),)  # 1.0 up to, but not including, 2.0
    supported_vendor = "My Instruments"
```

`supported_file_extensions` must be a tuple of non-empty strings. Upper and lower case are treated alike. If your format has no version, leave `supported_versions` empty. 

**Related pages:** [Declare which file-format versions a parser supports](declare-file-format-versions.md). 

### Recognize the file

`matches_file` checks whether a file is in your format. Recognize it from its content, not only from the file name. Here, the first line is enough:

```python title="parser.py"
    @classmethod
    def matches_file(cls, probe):
        # Every file of this example format starts with "SPECTRUM <version>".
        return (probe.text_head or "").startswith("SPECTRUM")
```

`probe.text_head` is the beginning of the file as text, or `None` if the file looks binary. For other formats, use `probe.head` (the first bytes), `probe.hdf5_root_keys` or `probe.tiff_tags`. `matches_file` runs for every input file and every parser, so keep it cheap.

### Read the version

`detect_version` returns the version as it is written in the file, here `"1.2"` from the line `SPECTRUM 1.2`, or `None` if the file has none:

```python title="parser.py"
    @classmethod
    def detect_version(cls, probe):
        words = probe.text_head.splitlines()[0].split()
        return words[1] if len(words) > 1 else None
```

The parser converts the string with `normalize_version` and compares it with `supported_versions`. You can also return a version tuple, e.g. `(1, 2)`. If your format has no version, leave out `detect_version`.

### Read the file

`_parse` reads the whole file and returns a dict of `ParsedData`, one per entry, keyed by a name you choose:

```python title="parser.py"
    def _parse(self, probe, **options):
        lines = probe.path.read_text().splitlines()[1:]
        return {
            "entry": ParsedData(
                data={"counts": np.array([float(line) for line in lines])},
                metadata={"instrument/vendor": self.supported_vendor},
                dims={"counts": ["channel"]},
            )
        }
```

Arrays go into `data`, flat metadata with `/`-separated keys into `metadata`, and dimension names into `dims`.

### Putting it all together

```python title="parser.py"
import numpy as np

from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData


class SpectrumTextParser(FileParser):
    supported_file_extensions = (".txt", ".dat")
    supported_versions = (((1, 0), (2, 0)),)  # 1.0 up to, but not including, 2.0
    supported_vendor = "My Instruments"

    @classmethod
    def matches_file(cls, probe):
        # Every file of this example format starts with "SPECTRUM <version>".
        return (probe.text_head or "").startswith("SPECTRUM")

    @classmethod
    def detect_version(cls, probe):
        words = probe.text_head.splitlines()[0].split()
        return words[1] if len(words) > 1 else None

    def _parse(self, probe, **options):
        lines = probe.path.read_text().splitlines()[1:]
        return {
            "entry": ParsedData(
                data={"counts": np.array([float(line) for line in lines])},
                metadata={"instrument/vendor": self.supported_vendor},
                dims={"counts": ["channel"]},
            )
        }
```

## 2. Add a parser for metadata files (optional)

If a file only adds metadata to the entries of another file, for example a quantification export next to the spectra, write a second parser for it and name the parsers whose entries it adds to:

```python
class SpectrumResultsParser(FileParser):
    role = "metadata"
    compatible_primary = (SpectrumTextParser,)
    supported_primary_versions = (((1, 5), None),)  # version 1.5 and newer
    supported_file_extensions = (".csv",)

    @classmethod
    def matches_file(cls, probe):
        return (probe.text_head or "").startswith("RESULTS")

    def _parse(self, probe, **options):
        rows = [line.split(",") for line in probe.path.read_text().splitlines()[1:]]
        return {"entry": ParsedData(metadata={f"results/{k}": v for k, v in rows})}
```

The reader adds the metadata to the main file for you (see step 3). Before it does, it checks that the metadata file works with the version of the main file. You can run this check yourself, for example in a test:

```python
from pynxtools.dataconverter.readers.parsers.probe import FileProbe

probe = FileProbe.from_path("spectrum.txt")
version = SpectrumTextParser.detect_version(probe)
result = SpectrumResultsParser.accepts_primary(SpectrumTextParser, version=version)
if not result:
    print(result.reason)
```

A parser with `role = "primary"` can set `compatible_primary` as well, if its files can also add metadata to another parser's entries.

## 3. Use the parsers in your reader

To use your parsers, list them in `file_parsers` in your reader:

```python
from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader


class SpectrumReader(MultiFormatReader):
    supported_nxdls = ["NXsimple"]
    file_parsers = [SpectrumTextParser, SpectrumResultsParser]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.extensions = {".json": self.set_config_file}
```

You don't need to write anything else. When you convert, the reader:

1. Finds the right parser for each input file, and lets it read the file. Only the `.json` config file is read by its handler in `self.extensions`.
2. Adds the metadata files to their main files, once all files are read. In this example, the values of the results file end up in the entry of the spectrum file. The order of the input files does not matter.
3. Stores what the parsers read in `self.parsed`, a dict `{entry name: ParsedData}`. One `ParsedData` is called a *parsed entry*. The reader writes one NeXus entry for each parsed entry.
4. Fills the template from the config file. `@attrs`, `@data` and `*` take their values from the parsed entry of the NeXus entry that is being filled. `get_attr`, `get_data` and `get_data_dims` do this by default, so you don't need to write them. You can still override them, or extend them with your own lookups, see [Learn > pynxtools > The MultiFormatReader as a reader superclass](../../learn/pynxtools/multi-format-reader.md#extend-the-default-lookups).

In the config file, you can then use the values with `@data:counts`, `@attrs:instrument/vendor` or `@attrs:results/C`.

If no parser can read a file, the conversion stops with an error that says why each parser rejected it. It also stops if two parsers can read the same file. To skip files that no parser can read, for example a README in your data folder, use `--skip-unsupported`. For details, see [Learn > pynxtools > File parsers](../../learn/pynxtools/file-parsers.md#file-parsers-and-the-multiformatreader).

## 4. Test your parsers

For the tests, put the parsers of your reader in a `ParserRegistry`:

```python
from pynxtools.dataconverter.readers.parsers.registry import ParserRegistry

REGISTRY = ParserRegistry(SpectrumReader.file_parsers)
```

- Check that no two parsers claim the same example file. `ambiguities` returns every file that more than one parser accepts, so for your example files it should return nothing:

    ```python
    from pathlib import Path


    def test_no_two_parsers_claim_the_same_file():
        assert REGISTRY.ambiguities(Path("tests/data").rglob("*")) == {}
    ```

- For each example file, check that `REGISTRY.identify` returns its own parser.
- Check the reasons for typical wrong files, for example an unsupported version.
- Check `parse` against the values you expect in `data` and `metadata`.

## Related pages

- [Learn > pynxtools > File parsers](../../learn/pynxtools/file-parsers.md)
- [Learn > pynxtools > The MultiFormatReader as a reader superclass](../../learn/pynxtools/multi-format-reader.md)
