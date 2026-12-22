# The MultiFormatReader as a reader superclass

!!! info
    Here, we will explain the inner workings of the `MultiFormatReader`. Note that there is also a how-to guide at [How-tos > pynxtools > Use the MultiFormatReader](../../how-tos/pynxtools/use-multi-format-reader.md) on how to implement a new reader off of the `MultiFormatReader` using a concrete example. In case you simply want to use the `MultiFormatReader` without understanding its inner logic, we recommend you start there.

There are three options for building a new `pynxtools` reader:

1. build the reader from scratch
2. inherit and extend the [**`BaseReader`**](https://github.com/FAIRmat-NFDI/pynxtools/blob/main/src/pynxtools/dataconverter/readers/base/reader.py)
3. inherit and extend the [**`MultiFormatReader`**](https://github.com/FAIRmat-NFDI/pynxtools/blob/main/src/pynxtools/dataconverter/readers/multi/reader.py)

While option 1 is generally not recommended, inheriting and extending the `BaseReader` has traditionally been the default solution for all existing pynxtools readers and reader plugins. The `BaseReader`, which is an abstract base class, has an essentially empty ```read``` function and is  thus only helpful for implementing the correct input/output design of the ```read``` function of any reader which is implemented off of it.

While building on the ```BaseReader``` allows for the most flexibility, in most cases it is desirable to implement a reader that can read in multiple file formats and then populate the NeXus file based on the read data, in compliance with a NeXus application definition. For this purpose, `pynxtools` has the [**`MultiFormatReader`**](https://github.com/FAIRmat-NFDI/pynxtools/blob/main/src/pynxtools/dataconverter/readers/multi/reader.py), which can be readily extended for any new data.

## The basic structure

For extending the `MultiFormatReader`, the following basic structure must be implemented:

```python title="multi/reader.py"
"""MyDataReader implementation for the DataConverter to convert mydata to NeXus."""
from typing import Any

from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader

class MyDataReader(MultiFormatReader):
    """MyDataReader implementation for the DataConverter to convert mydata to NeXus."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.extensions = {
            ".yml": self.handle_eln_file,
            ".yaml": self.handle_eln_file,
            ".json": self.set_config_file,
            # Here, one must add functions for handling any other file extension(s)
        }
# This has to be set to allow the convert script to use this reader. Set it to "MyDataReader".
READER = MyDataReader
```

In order to understand the capabilities of the `MultiFormatReader` and which methods need to be implemented when extending it, we will have a look at its ```read``` method:

```python title="multi/reader.py"
def read(
    self,
    template: dict = None,
    file_paths: tuple[str] = None,
    objects: Optional[tuple[Any]] = None,
    **kwargs,
) -> dict:
    self.kwargs = kwargs
    self.config_file = self.kwargs.get("config_file", self.config_file)
    self.overwrite_keys = self.kwargs.get("overwrite_keys", self.overwrite_keys)   
```

## Template initialization and processing order

An empty `Template` object is initialized that later gets filled from the data files later.

The template that the reader gets already has every path of the application definition, all under the placeholder NeXus entry `entry`. None of these paths has a value yet. This also holds for links that the application definition defines directly, with an NXDL `link` element: their target in the NXDL, for example `/NXentry/energy` in NXxas, is a path of NeXus classes, not a path in the file, so pynxtools cannot write it as a link. Write the links you need in the config file, with `@link:`.

```python title="multi/reader.py"
    template = Template(overwrite_keys=self.overwrite_keys)

    def get_processing_order(path: str) -> tuple[int, Union[str, int]]:
        """
        Returns the processing order of the file.
        """
        ext = os.path.splitext(path)[1]
        if self.processing_order is None or ext not in self.processing_order:
            return (1, ext)
        return (0, self.processing_order.index(ext))

    sorted_paths = sorted(file_paths, key=get_processing_order)
```

If the reader has a `self.processing_order`, the input files get sorted in this order.
If `self.overwrite_keys` is True, later files get precedent. For example, if `self.processing_order = [".yaml", ".hdf5"]`, any values coming from HDF5 files would overwrite values from the YAML files.

## Reading of input files

```python title="multi/reader.py"
    for file_path in sorted_paths:
        extension = os.path.splitext(file_path)[1].lower()
        if extension not in self.extensions:
            logger.warning(
                f"File {file_path} has an unsupported extension, ignoring file."
            )
            continue
        if not os.path.exists(file_path):
            logger.warning(f"File {file_path} does not exist, ignoring entry.")
            continue

        template.update(self.extensions.get(extension, lambda _: {})(file_path))
```

This parts reads in the data from all data files. The `MultiFormatReader` has an `extensions` property, which is a dictionary that for each file extension calls a function that reads in data from files with that extension. If the reader shall handle e.g. an HDF5 file, a method for handling this type of file should be added, i.e., `self.extensions[".hdf5"] = self.handle_hdf5`.
Note that these methods should also implement any logic depending on the provided data, i.e., it may not be sufficient to rely on the filename suffix, but the reader may also need to check for different file versions, binary signature, mimetype, etc.

Any of these methods should take as input only the file path, e.g.

```python title="multi/reader.py"
def handle_eln_file(self, file_path: str) -> dict[str, Any]
```

These methods must return a dictionary. One possibility is to return a dictionary that directly fills the template (see the `template.update` call above) with the data from the file. Another option is to return an empty dictionary (i.e., not fill the template at this stage) and only later fill the template from a config file (see below).

Note that for several input formats, standardized parser functions already exist within the `MultiFormatReader`. For example, YAML files can be parsed using the `pynxtools.dataconverter.readers.utils.parse_yml` function.

## ELN files

An ELN file is a YAML file where users add information that is not in the measurement files, such as the sample name or the user. To read ELN files, register `handle_eln_file` for `.yaml` and `.yml` in `self.extensions`. The config file then takes the values with the `@eln` prefix.

`handle_eln_file` reads every ELN file the same way:

- A value applies to every entry, unless a section `ENTRY[<name>]:` gives another value for that entry. A key `title` in the ELN file becomes `/ENTRY/title`.
- A section `ENTRY[<name>]:` holds values for that one entry only. For example, `ENTRY[entry_1]: {title: "My title"}` becomes `/ENTRY[entry_1]/title`. A flat key works too: `ENTRY[entry_1]/title: "My title"`.
- If a section names a NeXus entry that does not exist, for example because of a typo like `ENTRY[entry_11]:`, its values are never used. The reader logs a warning for it.
- YAML reads a date without quotes, for example `2024-05-01T10:00:00+00:00`, as a date object. The reader turns it into text, so you don't need quotes.
- A key `unit` becomes the `@units` attribute of its value.
- The class attribute `CONVERT_DICT` renames one part of a key. For example, `{"user": "USER[user]"}` turns `/ENTRY/user/name` into `/ENTRY/USER[user]/name`.
- The class attribute `REPLACE_NESTED` replaces a piece of text anywhere in a key. For example, `{"Instrument": "INSTRUMENT[instrument]"}` turns `/ENTRY/Instrument/name` into `/ENTRY/INSTRUMENT[instrument]/name`.
- Keys listed in the class attribute `ELN_IGNORE_KEYS` are skipped. Use this for settings that are not NeXus data, such as options for a file parser.
- Several ELN files are merged. If two files give different values for the same key, the conversion stops with a `ValueError` that names both files.
- The ELN files as they are, before any of these changes, are kept in `self.eln_raw`, by file path.

`get_eln_data` then finds the value for an `@eln` token. It looks for the path after `@eln:`, or for the config key if there is no path. It tries the value for this entry first, then the value for all entries. For example, for `/ENTRY[entry_1]/title` it first looks for `/ENTRY[entry_1]/title` and then for `/ENTRY/title`.

If nothing is found and the config has a bare `@eln` (without a path), it compares the instance names. Users often write only instance names in the ELN file, for example `instrument: {beam_incident: {incident_wavelength: 532}}`, which gives `/ENTRY/instrument/beam_incident/incident_wavelength`. The config key `/ENTRY[entry]/INSTRUMENT[instrument]/BEAM[beam_incident]/incident_wavelength` has the same instance names (`instrument`, `beam_incident`, `incident_wavelength`), so it finds this value. If two ELN keys have the same instance names, the conversion stops with a `ValueError`. Then write the path with `@eln:<path>` in the config file.

This only works if the ELN file uses the same instance names as the config file. Most configs write the instance names, like `beam_incident` above. If the reader creates instances while reading the data, for example, `beam_1` and `beam_2` for each beam in the measurement file, the ELN file must use these names too.

To change the ELN data in your plugin, change `self.eln_data` in `post_process`. It runs once, after all files are read and before the config file fills the template. This example adds the list of atom types from a chemical formula:

```python
from pynxtools.dataconverter.helpers import extract_atom_types


class MyDataReader(MultiFormatReader):
    def post_process(self):
        """Add the atom types of the sample, e.g. "O, Si" for "SiO2"."""
        formula = self.eln_data.get("/ENTRY/sample/chemical_formula")
        if formula:
            atom_types = extract_atom_types(formula)
            self.eln_data["/ENTRY/sample/atom_types"] = ", ".join(atom_types)
        return {}
```

## Setting default values in the template

```python title="multi/reader.py"
    setup_values = self.setup_template()
```

Next, the `setup_template` method can be implemented, which is used to populate the template with initial data that does not come from the files themselves. This may be used to set fixed information, e.g., about the reader. As an example, `NXentry/program_name` (which is defined as the name of program used to generate the NeXus file) can be set to `pynxtools-plugin` by making `setup_template` return a dictionary of the form

```json
{
  "/ENTRY/program_name": "pynxtools-plugin",
  "/ENTRY/program_name/@version": "v0.1.0"
}
```

A key that starts with `/ENTRY/` is written once for every NeXus entry, the same way as in the config file. A key that already names a NeXus entry, for example `/ENTRY[my_entry]/program_name`, is written for that NeXus entry only. The values go into the template after `post_process`, when the names of all NeXus entries are known.

!!! note
    `setup_template` must return **static, hard-coded values only**. It must not access the NXDL template structure or data read from input files. Any logic that depends on either belongs in `read()` (for template-dependent logic) or `post_process()` (for data-dependent dynamic entries).

## Handling objects

```python title="multi/reader.py"
    if objects is not None:
        template.update(self.handle_objects(objects))
```

Aside from data files, it is also possible to directly pass any Python objects to the `read` function (e.g., a numpy array with measurement data). In order to exploit this, the `handle_objects` method must implemented, which should return a dictionary that populates the template.

## Parsing the config file

Next up, we can make use of the config file, which is a JSON file that tells the reader which input data to use to populate the template. In other words, the config.json is used for ontology mapping between the input file paths and the NeXus application definition. Essentially, the config file should contain all keys that are present in the NXDL. A subset of a typical config file may look like this:

```json
{
  "/ENTRY/title": "@attrs:metadata/title", 
  "/ENTRY/USER[user]": {
    "name": "my_name",
  }, 
  "/ENTRY/INSTRUMENT[instrument]": {
    "name":"@eln",
    "temperature_sensor": {
      "value": "@attrs:metadata/temp",
      "value/@units": "K"
    }
  },
  "/ENTRY/SAMPLE[sample]": {
    "temperature_env": {
      "temperature_sensor": "@link:/entry/instrument/temperature_sensor"
    }
  },  
  "/ENTRY/data": {
    "@axes": "@data:dims",
    "AXISNAME_indices[@*_indices]": "@data:*.index",
    "@signal": "data",
    "data": "@data:mydata",
  }
}
```

Here, the `parse_flatten_json` method is used that allows us to write the config dict in the structured manner above and internally flattens it (so that it has a similar structure as the Template).

In the config file, one can

1. hard-code values (like the unit `"K"` in `"/ENTRY/INSTRUMENT[instrument]/temperature_sensor/value/@units"`) or
2. tell the reader where to search for data using the `@`-prefixes. For more on these prefixes, see below.

Note that in order to use a `link_callback` (see below), `create_link_dict` must be set to `False`, which means that at this stage, config values of the form `"@link:"/path/to/source/data"` get NOT yet converted to `{"link": "/path/to/source/data"}`.

### Config files in an older format

Some readers, such as pynxtools-spm and pynxtools-em, still use an older config format. In the format of pynxtools-spm, the config file is nested: groups contain other groups, and each field says where its value comes from with `raw_path`.

You can turn such a file into a normal config file with `convert_nested_config`:

```python
from pynxtools.dataconverter.readers.multi.legacy_configs import convert_nested_config

config, notes = convert_nested_config(nested_config, prefix="@attrs")
```

For example, this part of an older config file:

```json
"ENTRY[entry]": {
  "INSTRUMENT[instrument]": {
    "temperature": {"raw_path": "/Scan/Temperature", "@units": "@default:K"}
  }
}
```

becomes:

```json
"/ENTRY[entry]/INSTRUMENT[instrument]/temperature": "@attrs:/Scan/Temperature",
"/ENTRY[entry]/INSTRUMENT[instrument]/temperature/@units": "K"
```

What else is turned into the new format:

- A list of places in `raw_path` becomes a list of choices: the first place that has a value is used.
- `"@default:mesh"` becomes the fixed value `"mesh"`.
- `"@units"` works like `raw_path`: it is either a place in the file (`"@units": "/Scan/Temperature/unit"`) or a fixed unit (`"@units": "@default:K"`).
- `"@default_link:..."` becomes a link (`"@link:..."`).
- Other keys next to `raw_path`, such as `long_name`, become attributes.

Some parts cannot be turned into the new format, because the old reader fills them in Python code. Examples are groups with a `#note` and NXdata groups (plots). These parts are left out of the new config file, and each one is listed in `notes`. The reader still has to fill them in its Python code, so nothing is lost. Always read the notes and check the new config file before you use it.

Two more things to know:

- A fixed value that starts with `@` or `!` is also listed in the notes, because the MultiFormatReader reads such values in a special way.
- A link is always written, even if its target ends up empty. The old reader only wrote the link if the target had a value.

pynxtools-em uses a different older format. Its config files are Python dicts: `prefix_trg` is the start of each key in the template, `prefix_src` is the start of each place in the read data, and lists such as `use` and `map_to_f8` say which values go where. You can turn a list of such dicts into one normal config file with `convert_functor_configs`:

```python
from pynxtools.dataconverter.readers.multi.legacy_configs import convert_functor_configs

config, notes = convert_functor_configs([CONFIG_1, CONFIG_2], prefix="@attrs")
```

For example, this dict:

```python
{
    "prefix_trg": "/ENTRY[entry*]/measurement/instrument",
    "prefix_src": "",
    "use": [("fabrication/vendor", "FEI")],
    "map_to_f8": [("voltage", ureg.volt, "EBeam/HV", ureg.kilovolt)],
}
```

becomes:

```json
"/ENTRY/measurement/instrument/fabrication/vendor": "FEI",
"/ENTRY/measurement/instrument/voltage": "@formula:convert_units(${@attrs:EBeam/HV}, 'kilovolt', 'volt')",
"/ENTRY/measurement/instrument/voltage/@units": "volt"
```

The fixed value from `use` is written as it is. The voltage is read from `EBeam/HV` in kilovolt and converted to volt, so the new config file uses a formula for it. If the unit in the data and the unit in the file are the same, no formula is needed: the value is a normal lookup such as `"@attrs:EBeam/HV"`, and the unit goes to `@units`. The type in `map_to_f8`, `map_to_str` and so on is left out, because the validation already converts each value to the type that the NeXus definition asks for.

Some entries read more than one place. A list of places, such as `["X", "Y", "Z"]` for a position, becomes a formula that puts the values into one array: `"@formula:[${@attrs:X}, ${@attrs:Y}, ${@attrs:Z}]"`. An entry can also read its unit from the data, e.g. `("voltage", ureg.volt, "HV/value", "HV/unit")`. This becomes `"@formula:convert_units(${@attrs:HV/value}, ${@attrs:HV/unit}, 'volt')"`. A unix time stamp in `unix_to_iso8601` becomes a formula as well: `("start_time", "Time")` turns into `"@formula:parse_datetime(${@attrs:Time}, 'unix', 'UTC')"`.

The old reader sets a key again each time it finds a value, so the last value it finds wins. The MultiFormatReader works the other way round: in a list of choices, the first value it finds wins. That is why a list in `prefix_src`, or the same key in two entries, becomes a list of choices with the last one first.

In the old format, every `*` is replaced by a number while the reader runs. `ENTRY[entry*]` becomes `ENTRY`, because the MultiFormatReader fills `/ENTRY/` once for each entry anyway. One more `*`, as in `eventID[event*]`, stays in the key, and the place in the data gets `*/` in front, e.g. `"@attrs:*/EBeam/HV"`. The MultiFormatReader then fills one key for each name it finds and puts the same name in both places, so the reader can tell which event a value belongs to.

A few parts cannot be written in the new format, so they are left out and listed in `notes`. These are texts that the old reader joins with `", "`, and keys with two more `*`, or with a `*` both in the key and in the place in the data. As with the nested format, the reader still has to fill these parts in its Python code, so nothing is lost. Always read the notes before you use the new config file.

!!! warning

    Like `convert_nested_config`, `convert_functor_configs` is only there to move the plugins to the MultiFormatReader. It will be removed once pynxtools-em uses the MultiFormatReader.

## Data post processing

```python title="multi/reader.py"
    post_result = self.post_process()

    entry_names = list(self.get_entry_names())
    template.update(for_each_entry(setup_values, entry_names))
    if post_result:
        template.update(for_each_entry(post_result, entry_names))
    self.check_eln_entry_names(entry_names)
```

In case there is the need for any post-processing on the data and/or config dictionary _after_ they have been read, the `post_process` method can be implemented. For example, this can be helpful if there are multiple entities of a given NX_CLASS (for example, multiple detectors) on the same level and the config dict shall be set up to fill the template with all of these entities.

`post_process` can also return a dictionary of values for the template. As in `setup_template`, a key that starts with `/ENTRY/` is written once for every NeXus entry.

Some readers only know the names of their NeXus entries after `post_process`, for example because they read their files there. So the reader calls `get_entry_names` only at this point, and uses these names for the rest of `read`.

## Filling the template from the read-in data

```python title="multi/reader.py"
    verbose = self.verbose_messages()
    missing_keys: list[str] = []
    if self.config_dict:
        template.update(
            fill_from_config(
                self.config_dict,
                entry_names,
                self.callbacks,
                suppress_warning=not verbose,
                missing_keys=missing_keys,
            )
        )
    self.report_messages(entry_names, missing_keys, verbose)

    self.finalize(template)
    template.remove_none_values()

    return template
```

Next, the template is filled from the config dict using the data. `get_entry_names` returns the names of the NeXus entries to write. A file parser does not build NeXus entries: it only returns the parsed data, one parsed entry per measurement. By default, the reader writes one NeXus entry for each parsed entry and uses the same names (the keys of `self.parsed`), or `["entry"]` if no file parser returned anything. Readers without `file_parsers` that write more than one entry must implement `get_entry_names`, which shall return a list of all entry names. The `fill_from_config` method iterates through all of them and replaces the generic `/ENTRY/` in the config file by keys of the form `/ENTRY[my-entry]/` to fill the template.

Some config keys may find no value, for example because a file does not have that metadata. By default, the converter does not list them. It only shows one line at the end, for example "12 config keys found no value. Use --verbose to list them."

To see more, use the `verbose` option: `--verbose` on the command line, or `verbose: true` in the params file. The converter then lists:

- each config key that found no value,
- for readers with `file_parsers`: the metadata that was read, but that no config key used.

The `suppress_warning` keyword of `read` is no longer needed. It does nothing and gives a deprecation warning.

Here, we are using **callbacks**, which are used to bring in data based on `@`-prefixes in the config file. These are defined in the reader's ``__init__`` call using the `pynxtools.dataconverter.readers.multi.ParseJsonCallbacks` class:

```python title="multi/reader.py"
self.callbacks = ParseJsonCallbacks(
    attrs_callback=self.get_attr,
    data_callback=self.get_data,
    eln_callback=self.get_eln_data,
    dims=self.get_data_dims,
)
```

The `ParseJsonCallbacks` class has an attribute called `special_key_map` that makes use of these callbacks to populate the template based on the starting prefix of the config dict value:

```python title="multi/reader.py"
self.special_key_map = {
    "@attrs": attrs_callback if attrs_callback is not None else self.identity,
    "@link": link_callback if link_callback is not None else self.link_callback,
    "@data": data_callback if data_callback is not None else self.identity,
    "@eln": eln_callback if eln_callback is not None else self.identity,
}
```

That means, if the config file has an entry ```{"/ENTRY/title": "@attrs:metadata/title"}```, the `get_attr` method of the reader gets called and should return an attribute from the given path, i.e., in this case from `metadata/title`.

By default, the MultiFormatReader supports the following special prefixes:

- `@attrs`: To get metadata from the read-in experiment file(s). For a reader with `file_parsers`, the default `get_attr` method looks it up in the parsed entry. Otherwise, you need to implement the `get_attr` method in the reader.
- `@data`: To get measurement data from the read-in experiment file(s). For a reader with `file_parsers`, the default `get_data` method looks it up in the parsed entry. Otherwise, you need to implement the `get_data` method in the reader.
- `@eln`: To get metadata from additional ELN files. The default `get_eln_data` method reads the values that `handle_eln_file` stored (see [ELN files](#eln-files)).
- `@link`: To implement a link between two entities in the NeXus file. By default, the link callback returns a dict of the form {"link": value.replace("/entry/", f"/{self.entry_name}/")}, i.e., a generic `/entry/` get replaced by the actual `entry_name`.

The distinction between data and metadata is somewhat arbitrary here. The reason to have both of these prefixes is to have different methods to access different parts of the read-in data. For example, `@attrs` may just access key-value pairs of a read-in dictionary, whereas `@data` can handle different object types, e.g. xarrays. The implementation in the reader decides how to distinguish data and metadata and what each of the callbacks shall do.

In addition, the `get_data_dims` method returns the names that replace `*` in the config file (see the wildcard notation below). For a reader with `file_parsers`, the default method finds them in the parsed entry. Other readers override it.

All of `get_attr`, `get_data`, and `get_eln_data`  (as well as any similar method that might be implemented) should have the same call signature:

```python
def get_data(self, key: str, path: str) -> Any:
```

Here, `key` is the config dict key (e.g., `"/ENTRY[my-entry]/data/data"`) and path is the path that comes _after_ the prefix in the config file. In the example config file above, `path` would be `mydata`. With these two inputs, the reader should be able to return the correct data for this template key.

### Extend the default lookups

For a reader with `file_parsers`, `get_attr`, `get_data` and `get_data_dims` look up the values in the parsed entry by default. You can override them completely. If you only want to add your own lookup, call the default with `super()` first, and use your own code only if it finds nothing:

```python
class MyDataReader(MultiFormatReader):
    def get_data(self, key: str, path: str) -> Any:
        value = super().get_data(key, path)
        if value is None:
            value = self.my_own_lookup(key, path)
        return value
```

### Special rules

- **Lists as config value**: It is possible to write a list of possible configurations of the sort
  ```json
  "/ENTRY/title":"['@attrs:my_title', '@eln', 'no title']"
  ```
  The value must be a string which can be parsed as a list, with each item being a string itself. This allows to provide different options depending if the data exists for a given callback. For each list item , it is checked if a value can be returned and if so, the value is written. In this example, the converter would check (in order) the `@attrs` (with path `"my_title"`) and `@eln` (with path `""`) tokens and write the respective value if it exists. If not, it defaults to "no title".
  This concept can be particularly useful if the same config file is used for multiple measurement configurations, where for some setup, the same metadata may or may not be available.

    Note that with this notation, some of the options often find no value. This is fine: by default, they only count towards the summary line at the end. Use the `verbose` option to see them.

- **Wildcard notation**: There exists a wildcard notation (using `*`)
  ```json
  "/ENTRY/data/AXISNAME[*]": "@data:*.data",
  ```
  that allows filling multiple fields of the same type from a list of dimensions. This can be particularly helpful for writing `DATA` and `AXISNAME` fields that are all stored under similar paths in the read-in data.
  For a reader with `file_parsers`, the default `get_data_dims` finds the names in the keys of the parsed entry of the NeXus entry that is being filled. `*` stands for one part of a key, without `/`. For `@data:*.data`, it searches the data keys: if the parsed entry has the keys `energy.data` and `angle.data`, the names are `energy` and `angle`, and the config key becomes `AXISNAME[energy]` and `AXISNAME[angle]`. For `@attrs:`, it searches the metadata keys in the same way.
  A reader that inherits from the MultiFormatReader but has no `file_parsers` needs its own `get_data_dims` method. It gets the config key and the config value (e.g. `"@data:*.data"`), and should return the list of names that replace the wildcard.

    The same wildcard notation can also be used within a name to repeat entries with different names (e.g., field_*{my, name, etc} is converted into three keys with * replaced by my, name, etc, respectively). As an example, for multiple lenses and their voltage readouts, one could write:
  ```json
  "ELECTROMAGNETIC_LENS[lens_*{A,B,Foc}]": {
    "name": "*",
    "voltage": "@attrs:metadata/file/Lens:*:V",
    "voltage/@units": "V"
  },
  ```
  which would write `NXelectromagnetic_lens` instances named `lens_A`, `lens_B`, and `lens_Foc`.

- **Required fields in optional groups**: There will sometimes be the situation that there is an optional NeXus group in an application definition, that (if implemented) requires some sub-element. As an example, for the instrument's energy resolution, the only value expected to come from a data source is the `resolution`, whereas other fields are hardcoded.
  ```json
  "ENTRY/INSTRUMENT[instrument]/energy_resolution": {
    "resolution": "@attrs:metadata/instrument/electronanalyzer/energy_resolution",
    "resolution/@units": "meV",
    "physical_quantity": "energy"
  }
  ```
  Now, if there is no data for `@attrs:metadata/instrument/electronanalyzer/energy_resolution` available in a dataset, this will be skipped by the reader, and not available, yet the other entries are present. During validation, this means that the required field `resolution` of the optional group `energy_resolution` is not present, and thus a warning or error would be raised:
  ```console
  LookupError: The data entry, /ENTRY[entry]/INSTRUMENT[instrument]/ELECTRONANALYZER[electronanalyzer]/energy_resolution/physical_quantity, has an optional parent, /ENTRY[entry]/INSTRUMENT[instrument]/ELECTRONANALYZER[electronanalyzer]/energy_resolution, with required children set. Either provide no children for /ENTRY[entry]/INSTRUMENT[instrument]/ELECTRONANALYZER[electronanalyzer]/energy_resolution or provide all required ones.
  ```

    To circumvent this problem, there exists a notation using the `"!"` prefix. If you write
    ```json
    "ENTRY/INSTRUMENT[instrument]/energy_resolution/resolution": "!@attrs:metadata/instrument/electronanalyzer/energy_resolution"
    ```
    the whole parent group `/ENTRY/INSTRUMENT[instrument]/energy_resolution` will _not_ be written in case that there is no value for `@attrs:metadata/instrument/electronanalyzer/energy_resolution"`, thus preventing the aforementioned error.

- **Values with a unit**: A file parser can return a value together with its unit, as a `pint.Quantity`, e.g. `ureg.Quantity(30000, "V")`. Use the unit registry of pynxtools for this (`from pynxtools.units import ureg`). It is the same as in NOMAD, so NOMAD understands all units in the NeXus file. In the config file, you then only write the unit that you want in the NeXus file:
  ```json
  "/ENTRY/INSTRUMENT[instrument]/beam/voltage": "@attrs:HV",
  "/ENTRY/INSTRUMENT[instrument]/beam/voltage/@units": "kV"
  ```
  The NeXus file then gets `voltage = 30.0` with the unit `kV`. Other cases:

    - The config file gives no unit: the value is written in its own unit (here `volt`).
    - The unit in the config file does not fit, e.g. `"s"` for a voltage: you get a warning, and the value is written in its own unit.
    - The value has no unit: it is written as it is, with the unit from the config file.
    - The unit of the value is not known in the unit registry of pynxtools, e.g. a unit that a file parser defined itself: if the config file gives a unit, the value is converted to it. Otherwise, you get a warning, and the value is written with its unit as it is.

    This works for every reader, not only for the MultiFormatReader, and also for values from `post_process`.

- **Formulas**: A formula calculates a value from other values. Write `@formula:`, then the calculation. Put each value that you use inside `${...}`.

  Example: the pulse energy of a pulsed laser is its average power divided by its repetition rate.
  ```json
  "/ENTRY/INSTRUMENT[instrument]/laser/pulse_energy": "@formula:${@attrs:laser/power} / ${@attrs:laser/rep_rate}",
  "/ENTRY/INSTRUMENT[instrument]/laser/pulse_energy/@units": "mJ"
  ```
  If the input file specifies an average laser power of 2 W and a repetition rate of 1000 Hz, the calculated pulse energy of 2 mJ is stored in the NeXus file.

  **What can be referenced inside `${...}`**

    - A lookup: `${@attrs:...}`, `${@data:...}` or `${@eln:...}`.
    - A NeXus path from the same config file, e.g. `${/ENTRY/DATA[data]/energy}`.

  **Supported formula syntax**

    - Numbers, `+`, `-`, `*`, `/`, `**` (to the power of) and brackets.
    - Square brackets make a list. Example: `"@formula:[${@attrs:extent_x}, ${@attrs:extent_y}]"` writes both values together as one array.
    - These functions: `mean`, `sum`, `min`, `max`, `abs`, `sqrt`, `exp`, `log`, `log10`, `radians`, `degrees`, `sin`, `cos`, `tan`, `round`, and `convert_units`, `linspace` and `parse_datetime` (see below).
    - Formula evaluation is restricted to the expressions, operators, and functions listed above. This prevents arbitrary code execution through formulas in configuration files.
    - Formulas are still powerful: they change the values that are written to the NeXus file. Use them with care, and check the results.

  **Units**

    - A value gets the unit that the file has for it, in the key with `/@units` at the end. Example: if the file has 2 for `size_x` and `mm` for `size_x/@units`, then `${@data:size_x}` is 2 mm. This also works for a NeXus path, e.g. `${/ENTRY/size}` uses `/ENTRY/size/@units`. If the unit is not known, you get a warning, and the number is used without a unit. A unit without a dimension, e.g. `1` for a count, is left out, so the count can be used in `linspace`.
    - A plain number that is added to or subtracted from a value with a unit gets that unit. Example: with an energy of 100 eV, `${@data:energy} - 5` gives 95 eV. The same in a list: `[${@data:size_x}, 3]` gives `[2, 3] mm`. If you mean another unit, give the number its unit: `${@data:energy} - convert_units(5, 'meV', 'meV')`.
    - For values in `degC` or `degF`, an added number is a difference: 20 degC + 5 gives 25 degC. Two such values can only be subtracted or averaged, e.g. `mean([${@attrs:t1}, ${@attrs:t2}])`. For other calculations, convert them to `K` first.
    - A value with a unit keeps it in the calculation. In the example, 2 W divided by 1000 Hz gives 0.002 W/Hz, which is the same as 2 mJ. Because the config file asks for `mJ`, the result is converted and written as 2 mJ. Without the `@units` key, it would be written as 0.002 with the unit `watt / hertz`.
    - `convert_units(value, from_unit, to_unit)` gives a plain number a unit and converts it. Example: `"@formula:convert_units(${@attrs:HV}, 'V', 'kV')"` turns 30000 into 30 kV. Write the units in quotes. A unit can also come from the file, e.g. `${@attrs:HV_unit}`.
    - A unit must be short and simple: at most 100 characters, and a power must be a plain number from -25 to 25, e.g. `m**3`. If not, the formula gives a warning and no value.
    - In a list, either every value has a unit, or none has. The list gets the unit of the first value: 2 mm and 3 cm become 2 mm and 30 mm.

  **Angles**

    - `sin`, `cos` and `tan` expect radians. For an angle in degrees, use `radians(...)` first: `cos(radians(${@attrs:angle}))`. If the value already has the unit `deg`, this is not needed.
    - Example, the Stokes vector of light with the polarization angle `psi` in degrees: `"@formula:[1, cos(2 * radians(${@attrs:psi})), sin(2 * radians(${@attrs:psi})), 0]"`.

  **Other functions**

    - `linspace(start, stop, number)` makes evenly spaced values, based on numpy.linspace. Example: `linspace(0, 1, 3)` gives 0, 0.5 and 1. `start` and `stop` must be single numbers, and `start` can be larger than `stop`.
    - `parse_datetime(time, format, time_zone)` writes a time in the ISO 8601 form. Example: `"@formula:parse_datetime(${@attrs:start}, '%d.%m.%Y %H:%M', 'Europe/Berlin')"` turns `10.12.2026 15:00` into `2026-12-10T15:00:00+01:00`. The time zone is only used if the time has none. Without any time zone, the time is written without one, and you get a warning. For a unix time stamp (seconds since 1970), use the format `'unix'`: `"@formula:parse_datetime(${@attrs:time}, 'unix', 'Europe/Berlin')"`. A unix time stamp is the same moment everywhere, so without a time zone it is written in UTC.

  **Good to know**

    - Formulas are calculated after all other keys. So a formula can use a NeXus path from anywhere in the config file. This also works for the result of another formula: a formula that is needed is calculated first. Formulas that need each other in a loop, e.g. `a` needs `b` and `b` needs `a`, give a warning and no value. The same happens if more than 20 formulas wait for each other in a chain.
    - If a value in `${...}` is missing, the formula gives no value, like a lookup that finds nothing. `"!"` and lists of options work as usual.
    - Numbers that are stored as text in a file, e.g. `"3.5"`, are used as numbers. Other text cannot be used in a calculation.
    - A formula must give a number, a list of numbers or a value with a unit. If it gives anything else, e.g. a text, you get a warning and no value. Only `parse_datetime` gives a text: the date.
    - Limits keep the time and memory of a formula small: exponents go from -25 to 25, `linspace` makes at most 1,000,000 values, and two arrays are only combined value by value. A result that is too large or not defined, e.g. `exp(1000)` or `log(0)`, gives a warning and no value.
    - In a key with `*`, only the `*` inside `${...}` is replaced, e.g. `"AXISNAME[*]": "@formula:${@data:*.values} * 1000"`. The `*` outside still means "times".
    - A formula with a mistake, e.g. a missing bracket or an unknown function, gives a warning and no value.

## Last steps on the filled template

```python title="multi/reader.py"
    self.finalize(template)
```

After the template is filled, `read` calls `finalize(template)`. By default, it does two things: it writes how the file was created (see below), and it sets `/@default` to the entry that NeXus viewers open first. It sets `/@default` only if nothing set it yet (e.g. the config file), and only if that entry contains values.

The entry comes from `default_entry(entry_names)`, which returns the first entry by default. A reader can override it to choose another entry:

```python
class MyDataReader(MultiFormatReader):
    def default_entry(self, entry_names: list[str]) -> str | None:
        # Open the last entry first.
        return entry_names[-1] if entry_names else None
```

### How the file was created

Each entry also gets a group that says how the NeXus file was made. Anyone who opens the file later can see which plugin and which input files it came from. For an XPS file, it looks like this:

```text
entry/conversion                   (NXprocess)
  program             = pynxtools-xps
  version             = 0.6.0
  parameters                       (NXparameters)
    pynxtools_version = 0.17.0
    config_file       = config_vms.json
  input_file_1                     (NXnote)
    file_name         = region.vms
    description       = Read with VamasParser (file version 4).
```

- `program` and `version` name the plugin. pynxtools takes them from the installed plugin package when it loads the reader.
- `parameters` holds the pynxtools version and the name of the config file.
- There is one `input_file_...` group (`NXnote`) for each input file. It only holds information about the file, not the file itself: `file_name` gives its name, and if a file parser read the file, `description` says which parser it was and which file version it found.

`finalize` adds the group only to entries that contain values. If the config file already gives the `program` of the group, nothing is added. To give the group another name, or to switch it off, set `provenance_group_name` in your reader:

```python
class MyDataReader(MultiFormatReader):
    # Write no group about how the file was made.
    provenance_group_name = None
```

The plugin tests (`ReaderTest`) do not compare the two version values, because they change with every release.

### Your own last steps

If your reader needs to change the filled template, override `finalize` instead of `read`. Call `super().finalize(template)` at the end to keep the default steps:

```python
class MyDataReader(MultiFormatReader):
    def finalize(self, template: Template) -> None:
        template["/ENTRY[entry]/program_name"] = "my-data-reader"
        super().finalize(template)
```

!!! warning "Attention"
    Use `finalize` sparingly. Each loop over the whole template takes time. A value that depends on only one key is better set earlier, in the config file or in `get_data`. The default steps go through the template once, to find the entries that contain values. This stops as soon as every entry has a value.
