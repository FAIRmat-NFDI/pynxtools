# Validation of NeXus files in `pynxtools`

!!! info "This page is intended to give more information about the validation tools that are part of `pynxtools`. Please also have a look at our comprehensive [how-to guide](../../how-tos/pynxtools/validate-nexus-files.md) on NeXus validation."

Validation is a processing step during which the structure, concepts, and annotations of data in a file are checked for conformance with a specific version of the NeXus definitions. The processing yields a list of deviations between the actual formatting of individual data instances and their expected formatting. These deviations are typically categorized based on their severity. In effect, boolean or more nuanced conclusions can be drawn how closely the content of the file follows the definitions.

The validity of NeXus files is fundamental to ensure FAIR data. Validation ensures that key contextual information - such as the type of experiment, laser wavelength, applied voltage, structure of tabular data, units of measurement, referenced standards, measurement location, and acquisition time - matches the expected definitions and formats.

The NeXus application definitions define the minimum set of terms/concepts that must be reported for a given experiment (i.e., the required terms that you must add to the NeXus file in order to be compliant with that application definition). Application definitions may also define terms that are optional in the NeXus data file. Entries in NeXus files (which are instances of the [`NXentry`](https://manual.nexusformat.org/classes/base_classes/NXentry.html) base class) should report which definition they implement (under [`NXentry/definition`](https://manual.nexusformat.org/classes/base_classes/NXentry.html#nxentry-definition-field)). Such an entry is valid if all required concepts of the respective application definition are present and if all instance data within the entry adheres to the format and constraints defined in the application definition.

## Approach

One of the main advantages of using `pynxtools` is that it comes with its own validation tools. That is, it can be used to validate that a given NeXus/HDF5 file is compliant with a NeXus application definition.

The following use cases are covered by the validation in `pynxtools`:

- **Required concepts**: Warnings are logged if a required group/field/attribute is missing. This is also the case for required concepts within recommended/optional groups.
- **Namefitting**: NeXus allows for variable instance names for a given concept through the combination of uppercase notation and the `nameType` attribute (for more information see the [section on NeXus naming rules](../nexus/nexus-rules.md#name-resolution).) In the validation process, the name of any instance data is compared to the defined NeXus concepts. Errors are raised if a group/field uses a name defined for a concept of a different NeXus type (i.e., if a group in the instance data has the same name as a defined field). If given instance data cannot be fit to any concept, a warning is logged as well.
- **NeXus fields/attributes**:
    - For concepts where an [**enumeration**](https://manual.nexusformat.org/nxdl_desc.html#enumeration) is used, it is checked if the provided value is contained in the enumeration. For _closed_ enumerations, a warning is logged if the provided value does not match any of the enumeration choices. For _open_ enumerations, an info level message is logged in such cases.
    - Values of fields and attributes are checked against the [**NeXus data type**](https://manual.nexusformat.org/nxdl-types.html#index-0) and warnings are logged if a mismatch is detected.
    - Units for fields are validated using the Python units package [`pint`](https://pint.readthedocs.io/en/stable/) by confirming that the dimensionality of a given unit matches its [**NeXus Unit Category**](https://manual.nexusformat.org/nxdl-types.html#unit-categories-allowed-in-nxdl-specifications). Missing units and units for which no associated field is given also produce warning messages.
    - For NeXus attributes, a warning is logged if there is no associated group or field for the attribute.

- **NXDL symbol consistency**: Application definitions can declare [symbols](https://manual.nexusformat.org/nxdl_desc.html#symbolstype) to express that multiple fields share a common dimension size. After all fields in a group have been visited, the validator checks that every field that references the same symbol agrees on its size. A warning is emitted for each symbol where two or more fields report different sizes.
- **`NXdata`**: The [**`NXdata`**](https://manual.nexusformat.org/classes/base_classes/NXdata.html#nxdata) group plays a special role in NeXus as it is used to define [the plottable data](https://manual.nexusformat.org/examples/python/plotting/index.html), but also holds annotations that can be used to guide software tools on how to plot and slice these data. Identification of the signal and axes follows the three NeXus Data Plotting Standard conventions (v3/NIAC2014, v2/~2004, v1/oldest) implemented in `pynxtools.nexus.nxdata`. The following structural constraints are checked and reported as **WARNING**-level messages by both `pynx validate` and `pynx read`:

    | # | Rule | What is checked |
    |---|------|-----------------|
    | 1 | **`@axes` rank** | The number of entries in the `@axes` attribute must equal the number of dimensions of the signal dataset. |
    | 2 | **`AXISNAME_indices` count** | If an `AXISNAME_indices` attribute is present, the number of entries it contains must equal the number of dimensions of the corresponding axis dataset. |
    | 3 | **Missing signal** | The dataset named by `@signal` must exist in the group. |
    | 4 | **Missing axes** | Every axis name listed in `@axes` or referenced by `AXISNAME_indices` must exist as a dataset in the group. |
    | 5 | **Indices subset** | For each axis, the dimension positions implied by the `@axes` ordering must be a subset of (or equal to) those declared in `AXISNAME_indices`. |
    | 6 | **Shape correspondence** | For each dimension `i` listed in `AXISNAME_indices`, `AXISNAME.shape[i]` must equal `signal.shape[AXISNAME_indices[i]]`. A bin-edge tolerance of `+1` is allowed (i.e., the axis may have one extra point to represent bin edges). |
    | 7 | **Auxiliary signal shape** | Each dataset listed in `@auxiliary_signals` must have the same shape as the primary signal. |
    | 8 | **`FIELDNAME_errors` shape** | If a `{name}_errors` dataset is present (where `{name}` is the signal, an axis, or an auxiliary signal name), its shape must exactly match the shape of the corresponding `{name}` dataset. |
    | 9 | **No signal convention** | If an `NXdata` group contains datasets but no signal can be identified by any of the three plotting conventions (i.e., no `@signal` attribute and no v1/v2 fallback), a warning is raised. |

    All of these checks are implemented in the pure function `check_nxdata` in `pynxtools.nexus.nxdata`, which returns a list of `NXdataViolation` objects that both the validator and the annotator consume.
- **Links**: When writing NeXus files in HDF5, any group or field can be replaced by an [HDF5 link](https://manual.nexusformat.org/design.html#links) to another group/field. In the validation, these links are resolved and the validity of the resolved object against the NeXus definition is checked. In addition, the presence of the `@target` attribute (which is supposed to be set when using links) is checked.
- **Undocumented concepts**: In NeXus, it is allowed to add additional data that are not defined in the NeXus definitions (e.g., additional fields). In order to prevent unintended use of this feature (arising, for example, from misspelling of instance names), warnings are logged for any such additional data.
- **Reserved suffixes and prefixes**: NeXus defines a number of [reserved suffixes](https://manual.nexusformat.org/datarules.html#index-6). These are suffixes for the name of fields that can only be used if the actual field exists as well (e.g., the suffix `_set` in the field `temperature_set` would be used to report the setpoint for the field `temperature`). If the associated field does not exist, a warning is logged. In addition, NeXus also has a number of [reserved prefixes](https://manual.nexusformat.org/datarules.html#index-4), which can only be used in certain contexts (e.g., in a specific application definition). If such a prefix is used anywhere else, the validation tool produces a warning message.

## Validation use cases and tools

### As part of the dataconverter

During [data conversion](dataconverter-and-readers.md) within `pynxtools`, before writing the HDF5 file, by default the data are first checked against the provided application definition. In the conversion, we are using a [special combined notation](../nexus/nexus-primer.md#what-is-nexus) to indicate that instance paths shall match to NeXus concepts. As an example, the path `ENTRY[entry]/INSTRUMENT[instrument]/DETECTOR[detector]` indicates that we would like to create an HDF5 group at `/entry/instrument/detector` and that it shall match to the `NXdetector` group within `NXentry/NXinstrument`. While this notation enables connecting instances to concepts in a succinct way, it also requires more rigorous check to validate that the names for instances and data actually match. Therefore, additional validation checks are implemented and warnings are logged if the two names have a mismatch.

It is also possible to define in the data conversion process whether the data shall be [compressed in the HDF5 file](https://docs.hdfgroup.org/archive/support/HDF5/faq/compression.html). Warnings are logged if the given compression strength (which must be between 0 and 9) is incorrect.

During data conversion, the validation shows all warnings and info messages, with one exception. Some fields and attributes have an open list of suggested values (an open enumeration). To use a value that is not in the list on purpose, you mark it as custom: for a field, set its attribute `custom` to `true`; for an attribute `my_attribute`, add the attribute `my_attribute_custom` set to `true`. Then you already know that the value is not in the list, so this info message is only shown with `pynx convert --verbose`. `pynx validate` always shows all messages.

Since the validation is performed during the conversion, it is possible to automatically correct the data: as a convenience feature, any instance data that produces invalid files (e.g., when an HDF5 field would be named the same as a group in the NeXus definitions) are removed before writing the files. In addition, if a mismatch between the data type of the instance and the concept is detected, we convert these values silently if possible. As an example, we convert from int to float or from the string representation of bools (`"true"`/`"false"`) to actual booleans.

## `pynx validate`: Validate existing NeXus/HDF5 files

While we encourage NeXus users to convert their data using the `pynxtools` data conversion pipeline, we also realize that a lot of NeXus files are created using other applications. For such use cases, `pynxtools` provides a **standalone validator** (`pynx validate`). This CLI tool can be used to validate _existing_ HDF5 files against the NeXus application definition they claim to be compliant with. Read more in the [API documentation](../../reference/cli-api.md#nexus-file-validation-pynx-validate).

Validation of existing files is generally more straightforward than validating the `pynxtools` template as the NeXus type (i.e., group/fields/attributes) of instance data is easily detected from the file structure. Therefore, no additional special rules are applied in `pynx validate` other than those given above.

## `pynx read`: NeXus file reader and debugger

In addition to the validation tools mentioned above, there is another utility in `pynxtools` called **`pynx read`** (available from the command line after installation). This tool outputs a debug log for a given NeXus file by annotating the data and metadata entries with the schema definitions from the respective NeXus base classes and application definitions to which the file refers to. Read more in [Reference > API for command line tools > pynx read](../../reference/cli-api.md#nexus-file-annotator-pynx-read).

<!-- ??? info "Using a different set of NeXus definitions"

    The environment variable "NEXUS_DEF_PATH" can be set to a directory which contains the NeXus definitions as NXDL XML files. If this environment variable is not defined, the module will use the definitions in its bundle (see `src/pynxtools/definitions`)._

    The environment variable can be set as follows:
    ```
    export 'NEXUS_DEF_PATH'=<folder_path_that_contains_nexus_defs>
    ``` -->

## Limitations

While we try to cover most NeXus use cases in the validation, there are some checks that we do not apply consistently yet. These limitations are mostly due to inconsistencies in the standard or because a feature is seldom used (like [NeXus choices](https://manual.nexusformat.org/nxdl_desc.html#choicetype)). We are looking forward to resolving such ambiguities with the NeXus community going forward, after which a more rigorous implementation in the validation software is possible.

## Other validation software

There are several tools which can be used for validation of NeXus files.

1. [pynxtools](<https://github.com/FAIRmat-NFDI/pynxtools>) - our own software tool

2. [cnxvalidate: NeXus validation tool written in C](https://github.com/nexusformat/cnxvalidate)

3. [punx: Python Utilities for NeXus HDF5 files](https://github.com/prjemian/punx)

4. [nexpy/nxvalidate: A python API for validating NeXus file](https://github.com/nexpy/nxvalidate)

All are different and have individual advantages or disadvantages. We encourage users to have a look at the [how-to guide for these tools](../../how-tos/pynxtools/validate-nexus-files-other-tools.md) to learn more.
