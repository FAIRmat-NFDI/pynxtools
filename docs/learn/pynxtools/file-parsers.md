# File parsers

!!! info
    Here, we explain how file parsers recognize and read input files. For the steps to write a parser and to call it from your reader, see [How-tos > pynxtools > Write a file parser for your plugin](../../how-tos/pynxtools/write-a-file-parser.md).

A reader plugin often supports several file formats, or several versions of one format. Instead of each plugin writing its own detection and parsing logic, pynxtools offers four building blocks in `pynxtools.dataconverter.readers.parsers`:

- `FileProbe` (`probe.py`): a cheap, read-only view of one input file, shared by all parsers;
- `FileParser` (`file_parser.py`): the base class for a parser of one file format;
- `ParserRegistry` (`registry.py`): the parsers of a reader, and the choice of parser for each file;
- `ParsedData` (`parsed_data.py`): a container for what a parser read, which the config file addresses with `@data:` and `@attrs:`.

## Recognizing a file: `FileProbe`

A reader creates one `FileProbe` per input file, with `FileProbe.from_path(path)`. Every parser looks at the same probe, and the probe reads each piece of the file at most once:

| Attribute | What it gives |
|---|---|
| `path`, `size`, `suffixes` | the file, its size in bytes, and its lower-case suffixes, e.g. `(".mtex", ".h5")` |
| `head` | the first 64 KiB as bytes |
| `text_head` | the head as text, or `None` for binary files |
| `has_suffix(suffix)` | whether the name ends with `suffix`, ignoring case, e.g. `.mtex.h5` |
| `is_hdf5`, `hdf5_root_keys`, `hdf5_root_attrs` | HDF5 detection, and the names and attributes of the root group (no data is read) |
| `is_zip` | zip detection |
| `is_tiff`, `tiff_tags` | TIFF detection, and the tags of the first page (no image is read) |

None of these checks raises for an unreadable or corrupt file: a broken HDF5 file gives no keys, a broken TIFF no tags. `text_head` covers only the head, so a parser that needs content further into the file reads `path` itself.

`head` and `text_head` work for every format. Most formats can be recognized from them: a text format by its first line, a binary format by the bytes it starts with. For example, every SQLite file starts with the same 16 bytes:

```python
class SLEParser(FileParser):
    supported_file_extensions = (".sle",)

    @classmethod
    def matches_file(cls, probe):
        return probe.head.startswith(b"SQLite format 3\x00")
```

HDF5, zip and TIFF files get extra helpers because they are containers: their first bytes only tell which container it is, and what is inside can only be read with a library.

The table in [Tutorial > Bring your own data > Identify your format](../../tutorial/bring-your-own-data.md#identify-your-format) lists how common formats can be recognized; `FileProbe` already checks the HDF5, zip and TIFF signatures.

## Deciding whether a parser reads a file: `match`

`FileParser.match(probe)` checks, in this order:

1. the extension, against `supported_file_extensions`;
2. the content, with `matches_file`;
3. the version, with `detect_version` and `supported_versions`.

The content is checked before the version, so that a file of another format with the same extension (`.txt`, `.h5`, `.xml`) is rejected for its format, and `detect_version` only ever reads files of its own format.

`match` returns a `MatchResult` that is true if all checks passed. Otherwise it is false and its `reason` says why, for example:

```text
File 'scan.txt' has version 2.1, which SpectrumTextParser does not support. Supported versions: >= 1.0 and < 2.0.
```

`match` never raises. `matches_file` and `detect_version` are plugin code, so any error can occur in them; it becomes the reason, with its type, e.g. `KeyError: 'header'`. This way, one parser failing on another format's file does not stop the other parsers from being checked, and a reader can show the user why no parser accepted a file.

`match` and `detect_version` are class methods, so no parser is created and the file is not opened again until a parser is chosen. `parse(probe)` then calls the chosen parser's `_parse`, stores the returned entries in `data`, and sets the `source` of each entry to the parsed file, unless `_parse` set one.

## Primary and metadata parsers

Some measurements come as more than one file. In pynxtools-xps, for example, a VAMAS file (`.vms`) holds the spectra. After peak fitting, CasaXPS can export the quantification results of the same spectra as a `.csv` file, which holds no spectra of its own. The VAMAS parser is the *primary* parser: it reads the spectra and creates the entries. The CSV parser is a *metadata* parser: it adds the fit results to the entries of the VAMAS file and creates none.

A *primary* parser creates entries on its own. A parser for a file that only adds metadata to the entries of another file names the parsers whose entries it adds to in `compatible_primary`, and sets `role = "metadata"` if it can do nothing else. A primary parser can set `compatible_primary` too, if its files can also add to another parser's entries.

`accepts_primary(primary, version=None)` says whether a parser can add to the entries of `primary`:

- `primary` must be one of `compatible_primary`, or a subclass of one;
- if `supported_primary_versions` is set and `version` is given (the version of the primary file that was read), that version must lie in `supported_primary_versions`;
- without `version`, `supported_primary_versions` must only overlap with the `supported_versions` of `primary`. That says the two parsers work together for some files, not for a given file, so pass `version` whenever a primary file is known.

## Choosing a parser: `ParserRegistry`

A reader puts its parsers into a `ParserRegistry` and asks it which parser reads each file:

```python
from pynxtools.dataconverter.readers.parsers.registry import ParserRegistry

registry = ParserRegistry([SpectrumTextParser, SpectrumResultsParser])
parser = registry.identify("spectrum.txt")  # SpectrumTextParser
```

`identify` takes the path of the file, or its `FileProbe` if you already have one, and runs `match` of every parser on it:

- if exactly one parser accepts it, that parser is returned;
- if several accept it, the one with the longest matching extension wins, so a parser for `.mtex.h5` is chosen over a parser for any `.h5` file;
- if several accept it with equally long extensions, `identify` raises an `AmbiguousFormatError` that names them. Their `matches_file` checks must then be made stricter;
- if none accepts it, `identify` raises an `UnsupportedFileError` with the reason of every parser, for example:

```text
No parser supports file 'scan.txt':
  - SpectrumTextParser: File 'scan.txt' has version 2.1, which SpectrumTextParser does not support. Supported versions: >= 1.0 and < 2.0.
  - SpectrumResultsParser: File 'scan.txt' does not have an extension that SpectrumResultsParser supports. Supported extensions: .csv.
```

Two more methods help with metadata parsers and tests:

- `metadata_parsers_for(primary, version=None)` lists the registered parsers that can add metadata to the entries of `primary`, using `accepts_primary` for each parser;
- `ambiguities(paths)` returns every file in `paths` that `identify` would reject as ambiguous. A plugin test passes its example files and checks that the result is empty.

## Reading parsed values: `ParsedData`

A `ParsedData` holds:

- `data`: the arrays, addressed by `@data:<key>`. Values can be numpy arrays (also `np.memmap`, to map large binary files instead of loading them), `xarray.DataArray`, or an `HDF5Reference(file, path)` for a dataset that stays in its source HDF5 file;
- `metadata`: flat key-value metadata with `/`-separated keys, addressed by `@attrs:<key>`;
- `dims`: the dimension names per data key, used to expand `*` in config files;
- `source`: the file it was read from.

`get_metadata(path)` finds a key exactly, or else the first key that ends with `"/" + path`. Empty values give `None`, and a `datetime` is returned as an ISO 8601 string. For example:

```python
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData

entry = ParsedData(
    metadata={
        "instrument/analyser/energy/@units": "eV",
        "instrument/vendor": "My Instruments",
        "sample/name": "",
    }
)
entry.get_metadata("instrument/vendor")  # "My Instruments" (exact key)
entry.get_metadata("energy/@units")      # "eV" (key ending in "/energy/@units")
entry.get_metadata("sample/name")        # None (empty value)
entry.unused_metadata                    # set(): all three keys were looked up
```

If several keys end with `path`, a warning names them all; write the full key in the config file to pick another one. After the config file has been processed, `unused_metadata` lists the keys that no lookup used, which helps to find metadata the config file does not map yet.

## File parsers and the `MultiFormatReader`

To use file parsers in your reader, list them in `file_parsers`:

```python
from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader


class SpectrumReader(MultiFormatReader):
    supported_nxdls = ["NXsimple"]
    file_parsers = [SpectrumTextParser, SpectrumResultsParser]
```

When you convert, the reader handles each input file like this:

1. It sorts the files by `processing_order`.
2. If `self.extensions` has a handler for the file, for example for an ELN file, the handler reads it.
3. Otherwise, the `ParserRegistry` picks the parser for the file, and the parser reads it. The result is stored in `self.parsed`, a dict `{entry name: ParsedData}`. One `ParsedData` is called a *parsed entry*: what the parsers read for one NeXus entry.

The reader writes one NeXus entry for each parsed entry in `self.parsed`. When it fills a NeXus entry from the config file, `@attrs:<path>` and `@data:<path>` take their values from its parsed entry: `get_attr` uses `ParsedData.get_metadata`, and `get_data` uses `ParsedData.get_data`. An `xarray.DataArray` is given as a numpy array. For a `*` in the config file, `get_data_dims` finds the names in the keys of that parsed entry, see the wildcard notation in [Learn > pynxtools > The MultiFormatReader as a reader superclass](multi-format-reader.md#special-rules). So a reader with `file_parsers` doesn't need its own lookup methods. A reader that inherits from the MultiFormatReader but has no `file_parsers` needs its own `get_attr`, `get_data` and `get_data_dims` methods.

### Files that no parser can read

If no parser can read a file, the conversion stops with an `UnsupportedFileError`. The same happens for a file that does not exist, or for a folder.

To skip such files instead, add `--skip-unsupported`. The reader then shows a warning for each skipped file. This is useful when you convert a whole folder that also holds other files, such as a README:

```bash
pynx convert <data-folder> --reader <reader-name> --nxdl <application-definition> --skip-unsupported
```

If two parsers can read the same file, the conversion always stops, also with `--skip-unsupported`. This is a problem in the plugin, and its parsers must be fixed.

### Entries with the same name

Sometimes two files give an entry with the same name. By default, the conversion then stops with a `ValueError` that names both files, because only the reader knows how to combine them.

To combine them, override `combine_entries` in your reader. It is called after all files are read, once for each such name. In this example, later files overwrite the values of earlier ones:

```python
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData


class SpectrumReader(MultiFormatReader):
    supported_nxdls = ["NXsimple"]
    file_parsers = [SpectrumTextParser, SpectrumResultsParser]

    def combine_entries(self, name, entries):
        """Combine the entries in file order. Later files overwrite earlier ones."""
        data = {}
        metadata = {}
        for entry in entries:
            data.update(entry.data)
            metadata.update(entry.metadata)
        return ParsedData(data=data, metadata=metadata)
```

### Choosing the config file

After all files are read, the reader chooses the config file. The first of these wins:

1. the config file you give, with `-c` or as a `.json` input file;
2. the config for the parser that read the main files, from `parser_configs`;
3. the `default_config` of the reader.

The reader logs which config file it uses. If you give two config files, or your main files need different configs, the conversion stops with an error. Then convert the files separately, or give one config file for all of them with `-c`.

A file parser knows nothing about NeXus, so the reader links its parsers to their configs in `parser_configs`. Use `importlib.resources`, so that the paths also work when the plugin is installed as a package:

```python
from importlib.resources import files


class SpectrumReader(MultiFormatReader):
    supported_nxdls = ["NXsimple"]
    file_parsers = [SpectrumTextParser, SpectrumResultsParser]
    parser_configs = {
        SpectrumTextParser: files("pynxtools_spectrum") / "config" / "spectrum.json",
    }
```

A subclass of a parser uses the config of its parent class, unless it has its own. Only parsers of main files can have a config: metadata files add values to the main files, and the config of the main files maps them too.

If the parser alone is not enough to choose the config, override `config_for_parser`. For example, the same parser reads STM and AFM files, and only the ELN file says which one it is.

### Parser options

Some parsers have settings that change how they read a file, for example whether to remove alignment scans. A parser lists these options in `options_schema`, a dataclass with a default value for each option:

```python
from dataclasses import dataclass


@dataclass
class SpectrumOptions:
    remove_align: bool = True
    n_scans: int = 1


class SpectrumTextParser(FileParser):
    options_schema = SpectrumOptions
```

`_parse` gets every option as a keyword argument. An option that the user did not set has its default value.

Users set options on the command line with `--parser-option`, once for each option:

```bash
pynx convert <data-file> --reader <reader-name> --nxdl <application-definition> --parser-option remove_align=false --parser-option n_scans=3
```

In a params file, they use a `parser-options` section:

```yaml
dataconverter:
  reader: <reader-name>
  nxdl: <application-definition>
  input-file: <data-file>
  parser-options:
    remove_align: false
```

Older params files have parser options at the top level, next to `reader` and `nxdl`, for example `remove_align: false`. This still works if a parser of the reader knows the option, but it is deprecated and gives a warning. If an option is in both places, the value in `parser-options` is used.

Text from the command line is turned into the type of the option if that is `bool`, `int` or `float`. For example, `false`, `no`, and `off` become `False`.

The reader gives each parser only the options in its own `options_schema`. An option that no parser of the reader knows stops the conversion with an error that lists the known options and suggests the closest one, so a typo does not go unnoticed. A parser without `options_schema` gets no options from the reader.

## Related pages

- [How-tos > pynxtools > Write a file parser for your plugin](../../how-tos/pynxtools/write-a-file-parser.md)
- [How-tos > pynxtools > Declare which file-format versions a parser supports](../../how-tos/pynxtools/declare-file-format-versions.md)
- [Learn > pynxtools > The MultiFormatReader as a reader superclass](multi-format-reader.md)
