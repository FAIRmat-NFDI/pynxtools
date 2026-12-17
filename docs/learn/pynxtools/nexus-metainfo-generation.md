# NeXus Metainfo Generation

!!! warning "In development"
    This page describes a new code generation system currently under active development.
    The API, file layout, and generated output may change before this feature is
    officially released.

---

## Overview

The NeXus–NOMAD Metainfo refactor replaces the runtime XML compilation in `nomad/schema_packages/schema.py`
with a **persistent code generator** that reads the NeXus definitions through the `NexusNode` API
and writes one Python file per NXDL class. Each generated file is a normal importable Python module containing a single NOMAD `Section` class that carries structured annotations connecting every quantity and group back to its NXDL definition.

### What this provides

- **Importable, type-checkable Python classes**: Each NXDL class becomes a NOMAD `Section` class
  in a `.py` file, with structured annotations connecting every quantity and group back to NXDL.
- **Clean naming**: Quantities are named after their NXDL concept (`start_time`, not `start_time__field`).
- **One entry point per technique**: There is one `SchemaPackageEntryPoint` for the NeXus base classes (`nexus_base_classes`) plus one schema package entry point per scientific technique (`apm`, `xas`, `em`, ...), so a deployment can enable only the techniques it needs. `nexus_applications` still loads every technique at once.
- **Application definitions are Entry subclasses**: `Xps(Entry)` instead of a wrapper where `Xps` contains `XpsEntry` (see below).
- **Backward compatibility**: The old `nexus_schema` entry point is untouched; both systems coexist until we are sure the new schema works.

### Current status

- **Phase 1** (complete): 142 NXDL base classes (`category="base"`) generated and tested.
- **Phase 2** (complete): 85 application definitions (`category="application"`) generated; `nexus_applications` entry point active.

---

## Architecture

```
NexusNode API
    │  generate_tree_from(nx_name)
    │  → NexusDefinition root with NexusGroup/NexusField/NexusAttribute children
    ▼
nxdl_to_metainfo.py             ← generator
    │  build_context(nx_name)   ← builds Jinja2 template context
    │  render(context)          ← Jinja2 + ruff
    │  write_base_class(nx_name)
    ▼
metainfo/<folder>/<stem>.py ← generated Python files (one per NeXus definition) 
    ▼
metainfo/__init__.py            ← assembles NOMAD Packages, one per technique
    │  _build_package(technique, stems, module_prefix)
    ▼
NOMAD Package (section_definitions[])
```

---

## The NexusNode layer

### Why NexusNode, not raw XML

All NXDL attribute reading goes through the `NexusNode` API
(`pynxtools.nexus.nexus_tree`). No raw XML attribute access happens inside the
generator. This gives:

- **Inheritance resolution**: NexusNode follows the `extends` chain and merges attributes
  from parent classes. The generator never needs to know about inheritance.
- **Stable surface**: If the NXDL XML format changes, only `nexus_tree.py` needs to
  change; the generator and all generated files stay the same.
- **Testability**: unit tests target `NexusNode` properties, not generator output.

### `generate_tree_from()`

```python
from pynxtools.nexus.nexus_tree import generate_tree_from
root = generate_tree_from("NXdetector")
print(root.nx_type)     # "definition"
print(root.category)    # "base"
print(root.deprecated)  # None  (or a deprecation string)
for child in root.children:
    print(child.nx_type, child.name)  # "field" "data", "group" "NXtransformations", ...
```

`generate_tree_from(nx_name)` is the single entry point into the NexusNode tree. It:

1. Calls `get_nxdl_root_and_path(nx_name)` to load the primary XML element.
2. Builds the full inheritance chain via `get_all_parents_for()`.
3. Constructs a `NexusDefinition` root carrying definition-level metadata.
4. Recursively adds `NexusGroup`, `NexusField`, `NexusAttribute`, `NexusLink`, and
   `NexusChoice` children.

### Node class hierarchy

```
NexusNode (base)
├── NexusDefinition   — root of a generated tree; carries category, symbols, ignore_extra_*
├── NexusGroup        — group child; carries nx_class and occurrence_limits
├── NexusChoice       — choice element (multiple allowed types for one slot)
├── NexusLink         — link element
└── _NexusEntityBase  — shared base for field/attribute
    ├── NexusField    — field child; additionally carries unit, long_name, interpretation,
    │                   and deprecated plotting hints (signal, axis, axes, primary)
    └── NexusAttribute — attribute child; dtype/enum/shape only
```

### Key attributes per class

#### `NexusNode` (all subclasses inherit these)

| Attribute | Type | Source (NXDL) |
|-----------|------|--------------|
| `name` | `str` | element `@name` |
| `nx_type` | `str` | XML tag (`"definition"`, `"group"`, ...) |
| `name_type` | `str` | `@nameType` (default `"specified"`) |
| `optionality` | `str` | `@recommended`/`@required`/`@optional` |
| `variadic` | `bool` | derived from `name_type` |
| `deprecated` | `str \ None` | `@deprecated` |

#### `NexusDefinition`

| Attribute | Type | Source (NXDL) |
|-----------|------|--------------|
| `category` | `str` | `@category` (default `"base"`) |
| `ignore_extra_groups` | `bool` | `@ignoreExtraGroups` |
| `ignore_extra_fields` | `bool` | `@ignoreExtraFields` |
| `ignore_extra_attributes` | `bool` | `@ignoreExtraAttributes` |
| `symbols` | `dict[str, str]` | `<symbols>/<symbol>` elements |

#### `NexusGroup`

| Attribute | Type | Source (NXDL) |
|-----------|------|--------------|
| `nx_class` | `str` | `@type` |
| `occurrence_limits` | `tuple[int\None, int\None]` | `@minOccurs`/`@maxOccurs` |

#### `NexusField`

| Attribute | Type | Source (NXDL) |
|-----------|------|--------------|
| `dtype` | `str` | `@type` (default `"NX_CHAR"`) |
| `unit` | `str \ None` | `@units` |
| `shape` | `tuple \ None` | `<dimensions>` element |
| `dim_symbols` | `tuple \ None` | symbol names parallel to `shape` |
| `items` | `list[str] \ None` | `<enumeration>/<item>` |
| `open_enum` | `bool` | `<enumeration open="true">` |
| `long_name` | `str \ None` | `@long_name` |
| `interpretation` | `str \ None` | `@interpretation` |

#### `NexusAttribute`

Shares `dtype`, `shape`, `dim_symbols`, `items`, `open_enum` with `NexusField`.
Has no `unit`, `long_name`, `interpretation`, or plotting-hint attributes.

---

## Annotation models

Six `AnnotationModel` subclasses (one per NXDL node kind) carry all NeXus-specific metadata on generated sections and quantities. Each annotation is queryable
at runtime via `m_def.m_get_annotations("nexus_field")` etc.

### `NeXusDefinition`

Attached to `Section.m_def` of every top-level generated class.

```python
class NeXusDefinition(AnnotationModel):
    nx_class: str
    category: Literal["base", "application", "contributed"] = "base"
    restricts: bool = False
    ignore_extra_groups: bool = False
    ignore_extra_fields: bool = False
    ignore_extra_attributes: bool = False
    symbols: dict[str, str] | None = None
    deprecated: str | None = None
```

### `NeXusGroup`

On named concept class `m_def` (group with own quantities, same file) or on the
`SubSection` for cross-file group references.

```python
class NeXusGroup(AnnotationModel):
    nx_class: str
    name: str | None = None
    name_type: Literal["specified", "any", "partial"] = "specified"
    optionality: Literal["required", "recommended", "optional"] = "optional"
    min_occurs: int | None = None
    max_occurs: int | None = None
    deprecated: str | None = None
```

### `NeXusField`

Attached to every `Quantity` derived from a NXDL `<field>` element. Fields define the
type and shape of associated data, which may be scalar or array-valued. Fields may have
unit categories, interpretation hints, and long names.

```python
class NeXusField(AnnotationModel):
    name: str
    type: str = "NX_CHAR"
    units: str | None = None
    name_type: Literal["specified", "any", "partial"] = "specified"
    optionality: Literal["required", "recommended", "optional"] = "optional"
    enumeration: list[str] | None = None
    open_enum: bool = False
    interpretation: str | None = None
    long_name: str | None = None
    deprecated: str | None = None
```

### `NeXusAttribute`

Attached to every `Quantity` derived from a NXDL `<attribute>` element (either
group-level or field-level). Field-level attributes set `parent_field` to the
owning field name (e.g. `parent_field="energy"` for `energy__units`).

```python
class NeXusAttribute(AnnotationModel):
    name: str
    parent_field: str | None = None
    type: str = "NX_CHAR"
    name_type: Literal["specified", "any", "partial"] = "specified"
    optionality: Literal["required", "recommended", "optional"] = "optional"
    enumeration: list[str] | None = None
    open_enum: bool = False
    deprecated: str | None = None
```

### `NeXusLink`

Attached to a `Quantity(type=str)` derived from a NXDL `<link>` element.
The `target` is the schema-level default target path; the parser resolves the
actual HDF5 target at read time.

```python
class NeXusLink(AnnotationModel):
    name: str
    target: str
    optionality: Literal["required", "recommended", "optional"] = "optional"
    deprecated: str | None = None
```

### `NeXusChoice`

Attached to each `SubSection` representing one alternative in a NXDL `<choice>`
block. A choice allows exactly one NX class to occupy a named slot. One
`SubSection` is generated per alternative; all share the same `group_name`.

Naming: `{choice_name}_{class_suffix}` — e.g. `pixel_shape_off_geometry` and
`pixel_shape_cylindrical_geometry` for `<choice name="pixel_shape">`.

```python
class NeXusChoice(AnnotationModel):
    nx_class: str
    group_name: str
    optionality: Literal["required", "recommended", "optional"] = "optional"
    deprecated: str | None = None
```

### Summary: annotation placement

| NXDL element | Generated artifact | Annotation key |
|---|---|---|
| `<definition>` | top-level Section class `m_def` | `nexus_definition` |
| `<group>` (named concept) | concept class `m_def` | `nexus_group` |
| `<group>` (cross-file) | `SubSection` | `nexus_group` |
| `<field>` | `Quantity` | `nexus_field` |
| `<attribute>` | `Quantity` | `nexus_attribute` |
| `<link>` | `Quantity(type=str)` | `nexus_link` |
| `<choice>` alternative | `SubSection` | `nexus_choice` |

---

## Generated file layout

```
src/pynxtools/nomad/
    annotations.py              # NeXusDefinition + NeXusGroup + NeXusField + NeXusAttribute
                                #   + NeXusLink + NeXusChoice + registration
    converters/
        __init__.py
        _mapping.py             # nxdl_to_class_name, BASESECTIONS_MAP, type mapping
        nxdl_to_metainfo.py     # generator: NexusNode → .py via Jinja2
        templates/
            nexus.py.j2    # Jinja2 template
    metainfo/
        __init__.py             # public API: entry points + _build_package(), load_all_packages()
        base_classes/           # generated base class files
            __init__.py
            entry.py            # Entry(Object, basesections.Measurement)
            sample.py           # Sample(Object, basesections.CompositeSystem)
            detector.py
            ...
        applications/           # generated application definition files
            __init__.py
            arpes.py            # Arpes(Entry), application specialization of Entry
            xps.py              # Xps(Entry), application specialization of Entry
            ...
```

---

## Application Definitions

### The design principle: `Xps(Entry)` not `Xps(Object, Measurement)`

In NeXus, every application definition (e.g. `NXxps.nxdl.xml`) wraps exactly one `NXentry` at
the root level. This is supposed to be a container pattern. However, in practice, no application definition has anything outside of its `NXentry` group. Therefore, application definitions can be understood as **constraint templates**
that describe what an `NXentry` looks like in a specific measurement context.

Therefore, in Python/NOMAD, application definitions inherit from `Entry` directly:

```python
class Xps(Entry):
    m_def = Section(
        a_nexus_definition=NeXusDefinition(nx_class="NXxps", category="application"),
    )
    # SubSections and Quantities from inside NXxps's NXentry group,
    # with XPS-specific optionality
```

- `Xps` **is** a specialized kind of `Entry`, not a wrapper around an entry.
- Parser logic is simpler: directly instantiate `Xps` when an HDF5 file's `NX_class` attribute says `"NXxps"`.
- Inheritance chain is clear: `Object → Entry → Xps`.
- 1:1 mapping of NXentry to NOMAD entry is preserved.

**Named concepts** in applications follow the same rule as base classes: a named concept class
is generated only when a group defines its own quantities. Inherited groups point directly at the
base class.

```python
# Generated only if CoordinateSystem has own quantities:
class XpsCoordinateSystem(CoordinateSystem):
    # XPS-specific changes to the coordinate_system group

# SubSection on Xps uses it if generated, else references the base:
coordinate_system = SubSection(section_def=XpsCoordinateSystem)
```

### Example generated file (`entry.py`, excerpt)

```python
from nomad.datamodel.metainfo import basesections
from nomad.datamodel.metainfo.basesections import BaseSection
from pynxtools.nomad.annotations import NeXusDefinition, NeXusField, NeXusGroup
from pynxtools.nomad.metainfo.base_classes.object import Object
from pynxtools.nomad.metainfo.base_classes.user import User

class Entry(Object, basesections.Measurement):
    """Description of a complete, self-consistent measurement."""

    m_def = Section(
        links=[
            "https://fairmat-nfdi.github.io/nexus_definitions/classes/base_classes/NXentry.html#nxentry"
        ],
        categories=[ExperimentCategory],
        a_schema=SchemaAnnotation(label="Entry", enabled=False),
        a_nexus_definition=NeXusDefinition(
            nx_class="NXentry",
            category="base",
        ),
    )

    # Cross-file SubSection: a_nexus_group lives on the SubSection itself
    # because Detector is defined in a separate file.
    data = SubSection(
        section_def="pynxtools.nomad.metainfo.base_classes.data.Data",
        repeats=True,
        variable=True,
        description=(
            ...
        ),
        a_nexus_group=NeXusGroup(
            nx_class="NXdata",
            name=None,
            name_type="any",
            optionality="optional",
        ),
    )

    # Named concept SubSection: a_nexus_group lives on EntryThumbnail.m_def.
    # No description here, EntryThumbnail's own docstring already carries it.
    thumbnail = SubSection(
        section_def="pynxtools.nomad.metainfo.base_classes.entry.EntryThumbnail",
        repeats=False,
    )

    start_time = Quantity(
        type=Datetime,
        links=[
            "https://fairmat-nfdi.github.io/nexus_definitions/classes/base_classes/NXentry.html#nxentry-start-time-field"
        ],
        description=("Starting time of measurement"),
        a_nexus_field=NeXusField(
            name="start_time",
            type="NX_DATE_TIME",
            name_type="specified",
            optionality="optional",
        ),
        a_eln=ELNAnnotation(
            component=ELNComponentEnum.DateTimeEditQuantity,
        ),
    )

    def normalize(self, archive: EntryArchive, logger: BoundLogger) -> None:
        super().normalize(archive, logger)
        ...


class EntryThumbnail(Note):
    """
    A small image that is representative of the entry. An example of this is a
    640x480 jpeg image automatically produced by a low resolution plot of the
    NXdata.
    """

    m_def = Section(
        links=[
            "https://fairmat-nfdi.github.io/nexus_definitions/classes/base_classes/NXentry.html#nxentry-thumbnail-group"
        ],
        a_nexus_group=NeXusGroup(
            nx_class="NXnote",
            name="thumbnail",
            name_type="specified",
            optionality="optional",
        ),
    )

    type = Quantity(
        type=MEnum(["image/*"]),
        links=[
            "https://fairmat-nfdi.github.io/nexus_definitions/classes/base_classes/NXentry.html#nxentry-thumbnail-type-attribute"
        ],
        description=("The mime type should be an ``image/*``"),
        a_nexus_attribute=NeXusAttribute(
            name="type",
            type="NX_CHAR",
            name_type="specified",
            optionality="optional",
            enumeration=["image/*"],
            deprecated="Use the `type` field instead",
        ),
        a_eln=ELNAnnotation(
            component=ELNComponentEnum.EnumEditQuantity,
            default="image/*",
        ),
    )

    def normalize(self, archive: EntryArchive, logger: BoundLogger) -> None:
        super().normalize(archive, logger)
```

### Named concepts vs. cross-file `SubSections`

A named concept class is generated only when the group defines **its own quantities** that
differ from the generic class: changed optionality, extra fields, different
type/units/enumeration, or a description that diverges from the base class. Groups that
exist purely for occurrence context (e.g. a `backgroundBACKGROUND` group with no
additional fields and the same documentation as the base) point their `SubSection`
directly at the generic class; no named concept class is generated. This rule also prevents
circular imports since every class transitively extends `Object` (the generated `NXobject`
class).

| SubSection target | `a_nexus_group` location |
|---|---|
| Class defined in **this same file** (named concept) | On the concept class `m_def` |
| Class defined in **another file** (cross-file reference) | On the `SubSection` |

This means: named concept classes fully self-describe their occurrence context.
Cross-file `SubSections` carry the occurrence context because the target class is generic
and may appear in multiple parent contexts.

### `repeats` derivation

The `repeats` flag on a generated `SubSection` is derived from the NXDL `@maxOccurs`
attribute (via `NexusGroup.occurrence_limits[1]`):

- `repeats=True` if more than one instance is structurally allowed. This is the case if
  the group is variadic (`name_type` is `"any"` or `"partial"`) **and** `maxOccurs`
  is absent or greater than 1, **or** the group is fixed-name but NXDL explicitly sets
  `maxOccurs > 1`.
- `repeats=False` otherwise, including the case where a variadic group has
  `maxOccurs=1` (meaning exactly one instance with a user-chosen name is allowed but
  not more).

`None` in `occurrence_limits` means the attribute was absent from the NXDL, which is
treated as unbounded.

---

## Shape representation

NXDL `<dimensions>` elements map to `shape` on the generated `Quantity` —
for **attributes** only. An attribute is not an addressable HDF5 object, so
it keeps its array value directly:

```python
# NXDL <attribute> with <dimensions rank="1"><dim index="1" value="n"/></dimensions>
some_attr = Quantity(
    type=np.float64,
    shape=["*"],
    ...
)
```

**Fields** become `HDF5Reference`-typed instead, whenever they are array-valued — either because the NXDL declares `<dimensions>`, or, inside an `NXdata`-derived class, because rank is only known at parse time (e.g. `NXdata`'s own `DATA`/`AXISNAME` fields, which declare no `<dimensions>` at all). The array is never copied into the archive. The `Quantity` instead stores a reference string to the dataset in the source HDF5/NeXus file (`<file>#/<hdf5_path>`), resolved at parse time in pynxtools's NOMAD parser. `shape`, `unit`, `dimensionality`, and `flexible_unit` don't apply to a reference and are omitted. No ELN component is attached — there is nothing to edit.

```python
# NXDL: <field name="data" type="NX_FLOAT" units="NX_ANY"> inside an NXdata group
data = Quantity(
    type=HDF5Reference,
    links=[...],
    ...
)
```

Concrete integer dimension sizes are preserved as-is on attributes; unbounded
or symbolically-named dimensions (e.g. `nP`, `nz`) become the wildcard `"*"`.
NOMAD does not interpret NeXus symbol names. Symbol definitions from the NXDL
`<symbols>` block are preserved in `NeXusDefinition.symbols` on the class
`m_def`.

---

## Units

A NXDL `<field>`'s `@units` category (e.g. `NX_ENERGY`) maps to `dimensionality`
(a pint-parseable dimensionality string) and `default_unit` on the generated
`Quantity`:

```python
# NXDL: <field name="energy" type="NX_FLOAT" units="NX_ENERGY">
energy = Quantity(
    type=np.float64,
    unit="joule",
    ...
)
```

`NX_ANY` is different: it means the field's unit is **not fixed by the
schema at all** — the actual unit varies per file/value. There is no
`dimensionality`/`unit` to assign, so instead the generated `Quantity` gets
`flexible_unit=True` — a first-class NOMAD `Quantity` parameter for exactly
this case ("this quantity may have a unit that is not the default unit");
NOMAD then stores the value in full-storage mode (`MQuantity`), preserving
whichever unit was actually written:

```python
# NXDL: <field name="resolution" type="NX_FLOAT" units="NX_ANY">
resolution = Quantity(
    type=np.float64,
    flexible_unit=True,
    ...
    a_eln=ELNAnnotation(component=ELNComponentEnum.NumberEditQuantity),
)
```

No special ELN handling is needed beyond the usual `NumberEditQuantity`: its
GUI implementation already supports typing a value together with any unit
(and a unit-selection dropdown) when the field has no fixed dimensionality —
exactly the `NX_ANY` case.

---

## Field statistics

Numeric array quantities inside an `NXdata`-derived class get four parallel
scalar quantities generated automatically, so the array's summary statistics are searchable even though the array itself is not:

```python
# NXDL: <field name="energy" type="NX_FLOAT" units="NX_ENERGY"> inside an NXdata group
energy = Quantity(type=np.float64, ...)
energy__min = Quantity(
    type=np.float64,
    description="Minimum of energy, computed over the full array at parse time.",
)
energy__max = Quantity(
    type=np.float64,
    description="Maximum of energy, computed over the full array at parse time.",
)
energy__size = Quantity(
    type=np.int64,
    description="Number of elements of energy in the HDF5 file.",
)
energy__ndim = Quantity(
    type=np.int8,
    description="Number of dimensions of energy in the HDF5 file.",
)
```
Note that this applies only to fields in an ``NXdata`` group. Statistics are
generated exclusively for data arrays, not for arbitrary quantities elsewhere
in the schema.  Restricting statistics to data arrays keeps the generated schema manageable while covering the primary data intended for searching.

---

## Provenance-tracked regeneration

Generated files may carry hand-written content: a custom `normalize()`, an added quantity, an extra import. Regeneration must refresh the generated parts without destroying those hand edits. It does this with a sidecar manifest, `generated_manifest.json`, written next to the generated package (alongside `base_classes/` and `applications/`).

### The manifest

For each generated module and class, the manifest records the members and imports
the **generator creates** and a content fingerprint of each. It is written and
refreshed automatically on every regeneration and **must never be hand-edited** — keep editing the NXDL or the generated `.py` file exactly as before.

The fingerprint ignores pure formatting (indentation, line wrapping), so a
`ruff`-only reshaping of an otherwise-unchanged member does not read as a change.

### How a member is classified on regeneration

Using the manifest from the previous run, each member in the existing file falls
into one of three cases:

| Case | Detection | Result |
|---|---|---|
| Untouched generated | generator-owned, fingerprint unchanged | replaced by the fresh template (or dropped if the template no longer emits it — see tiers) |
| Hand-modified generated | generator-owned, fingerprint changed | **preserved** (manual version kept) |
| Hand-added | not in the manifest | **preserved** |

Imports are handled the same way: a hand-added import (not generator-owned) is
preserved; the generated import set is refreshed.

### Tier policy for obsolete members

An *obsolete* member is one the generator used to emit but the current template no
longer does (e.g. after a generator bug fix, or a member now inherited from a parent class). Whether it is dropped depends on the definition's source tier:

- **`contributed_definitions/`** (volatile): obsolete generated members are always
  dropped.
- **accepted NIAC `base_classes/` + `applications/`** (stable standards): add-only
  by default — a routine regeneration never removes an existing generated member,
  so a definitions bump does not churn or shrink the stable schema.

Pass **`--fix`** to lift the accepted-tier protection for a *generator-fix* pass:
obsolete generated members are then dropped across all tiers. Hand-modified and
hand-added content is preserved regardless of `--fix`.

### Seeding the manifest (one-time bootstrap)

The manifest records information the `.py` files do not have: which members the
generator owns. A generated `Quantity(...)` and a hand-added one look identical in
the file, so this must be written down separately, and written down once.

It is seeded **explicitly** by calling `bootstrap_manifest()` once on an already-generated tree — it records `generated_manifest.json` from the
generator's current output and touches no `.py` file:

```python
from pynxtools.nomad.converters.nxdl_to_metainfo import bootstrap_manifest
bootstrap_manifest()  # writes generated_manifest.json; commit it
```

This is deterministic: the owned set is exactly what the generator produces. A
hand-added member is absent from that output, so it is simply not recorded as
owned and is preserved on later runs; a hand-modified generated member is recorded
with its *generated* fingerprint, so a later run sees the on-disk body differ and
preserves it. It assumes the committed `.py` content matches current generator
output (regenerate first if unsure).

There is no auto-bootstrap: until the manifest exists, a regeneration cannot tell a generated member from a hand edit, so it leaves existing files untouched rather than guess. Once the manifest is committed, every ordinary `generate-metainfo` run maintains it automatically.

### `--force` and `--dry-run`

- `--force` overwrites files completely, ignoring the manifest and **all** hand
  content. Use only to rebuild from scratch; it will delete hand edits.
- `--dry-run` reports whether files would change and writes nothing.

---

## CLI

```bash
# Generate one class (base or application)
pynx nomad generate-metainfo --nxdl NXentry
pynx nomad generate-metainfo --nxdl NXarpes

# Generate all base classes
pynx nomad generate-metainfo --all-base

# Generate all application definitions
pynx nomad generate-metainfo --all-applications

# Generate all categories (applications first, then base classes)
pynx nomad generate-metainfo --all

# CI check: fail if committed files differ from what the generator would produce
pynx nomad generate-metainfo --all --dry-run

# Generator-fix pass: also drop now-obsolete generated members from the accepted
# NIAC standards, not just contributed definitions (hand edits still preserved)
pynx nomad generate-metainfo --all --fix

# Rebuild from scratch, discarding ALL hand edits (rarely needed)
pynx nomad generate-metainfo --all --force

# Generate into a different package (e.g. nomad-measurements)
pynx nomad generate-metainfo --all --output-dir ../nomad-measurements/nexus/metainfo/base_classes
```

---

## Package assembly

`metainfo/__init__.py`'s `_build_package()` imports the generated modules for one technique and assembles them into one NOMAD `Package`. `packages` (in the same file) maps each technique to its module stems; it is a routing table only and says nothing about file/folder layout.

```python
from pynxtools.nomad.metainfo import apm

pkg_apm = apm.load()
print(len(pkg_apm.section_definitions), "APM sections")
```

Loading one technique can also load others. If its application definitions build on definitions from another technique, that whole technique package is loaded too. For example, enabling `spm` also loads `scan`, because `NXspm` extends `NXsensor_scan`.

`load_all_packages()` builds every technique's package at once (used by the `nexus_applications` entry point and by standalone scripts/tests that haven't gone through NOMAD's own plugin loading).

During package assembly, `__init_metainfo__()` resolves all `SubSection.section_def` string fully qualified names (FQNs) into live class references.
---

## Inheritance chain

Every generated class extends its **NeXus parent** class (the Python class generated from
the NXDL `extends` attribute) and — where a semantic match exists — additionally inherits
from the corresponding NOMAD base section:

```python
class Object(BaseSection): ...            # NXobject → root
class Entry(Object, basesections.Measurement): ...
class Sample(Component, basesections.CompositeSystem): ...
class SampleComponent(Component, basesections.Component): ...
...
```

The NOMAD base section is imported **as the module** (`from nomad.datamodel.metainfo import
basesections`) and used as `basesections.Measurement` in the class signature. This avoids
name collisions when the generated NeXus class and the NOMAD base share the same Python
name (e.g. both `Component`).

The secondary NOMAD base is only added when the NeXus `extends` chain does not already
provide it; thus preventing duplicate entries in the method resolution order (MRO).

| NXDL class | Generated class signature |
|-----------|--------------------------|
| `NXobject` | `Object(BaseSection)` |
| `NXentry` | `Entry(Object, basesections.Measurement)` |
| `NXprocess` | `Process(Object, basesections.ActivityStep)` |
| `NXsample` | `Sample(Component, basesections.CompositeSystem)` |
| `NXsample_component` | `SampleComponent(Component, basesections.Component)` |
| `NXfabrication` | `Fabrication(Object, basesections.Instrument)` |
| `NXdata` | `Data(Object, basesections.ActivityResult)` |
| all others | `<Class>(Object)` |

!!! warning "In development"
    This mapping is still being refactored, alongside the refactoring of the Base Sections v2. `NXprocess`, `NXfabrication`, and `NXdata` are especially not mapped in a proper way; this still needs to be addressed later.

---

## Naming conventions

### Class names

Top-level classes — one per generated NXDL class — are camel-cased directly from
the NXDL name: `nxdl_to_class_name("NXmicrostructure_ipf")` → `"MicrostructureIpf"`.

**Named concept classes** are generated for a group occurrence that adds its own
quantities/children beyond its generic class (e.g. `MpesInstrument` for the
`INSTRUMENT` group inside `NXmpes`). They are are named `{ParentClassName}{Suffix}`,
where `Suffix` depends on the group's `name_type`, exactly like [Subsection
names](#subsection-names) below but CamelCased instead of lowercased:

- `name_type="specified"`: suffix from the NXDL name, e.g. `temperature_log` →
  `TemperatureLog` → `SampleTemperatureLog`.
- `name_type="any"`: suffix from `node.name` — the NXDL's explicit `name=`
  attribute if it has one (e.g. `name="BIAS_SWEEP"` → `BiasSweep` →
  `StsInstrumentBiasSweep`), otherwise the NX class itself (e.g. any `NXlog` →
  `Log` → `ObjectLog`).
- `name_type="partial"`: the lower-case prefix of the partial name is
  CamelCased (splitting on `_`, same as the "specified" case), then the
  upper-case marker is appended as-is — e.g. `peakPEAK` → `Peak` → `FitPeak`,
  or `voltage_sensorTAG` → `VoltageSensorTAG` →
  `SpmInstrumentVoltageSensorTAG` (not `Voltage_sensorTAG`, which is what a
  naive "just uppercase the first letter" rule would produce).

If the resulting name would equal the base class name itself (circular
inheritance, e.g. `NXapm_measurement`'s own `measurement` child resolving to
`ApmMeasurement` == its own base `ApmMeasurement`), it is re-prefixed with the
full type-based name instead — e.g. `ApmApmMeasurement`. This is intentional,
not a naming bug.

### Quantity names

Field and attribute names are kept as-is (NeXus convention uses snake_case
throughout). Two cases get a `_quantity` suffix instead:

- **Python keywords**, always — e.g. `lambda` → `lambda_quantity`.
- **An array-shaped field** named like a NOMAD `BaseSection` quantity
  (`name`, `datetime`, `lab_id`, `description`) — e.g. a `shape=["*"]` field
  literally named `name` → `name_quantity`.

A **scalar** field named like one of those four is *not* suffixed — NOMAD
allows a subclass to directly override an inherited quantity, replacing it
cleanly rather than merging or conflicting with it (confirmed by reading
`Section.__init_metainfo__()` in `nomad/metainfo/metainfo.py`: it only raises
`MetainfoError` when overriding properties are different *kinds* — Quantity
vs. SubSection — never for two Quantities of different type/shape; and
confirmed type-compatible — `str`/`Datetime` as appropriate — across every
occurrence of these four names in the whole NXDL corpus).

The array case is still suffixed even though NOMAD itself wouldn't object,
because `BaseSection`'s own `normalize()` and related logic
(`nomad/datamodel/metainfo/basesections.py`) treat `self.name`/
`self.datetime`/etc. as scalars throughout its inheritance chain (e.g.
`archive.metadata.entry_name = self.name`, `Workflow(name=self.name)`) — an
array there is accepted by NOMAD's metaclass but silently wrong at runtime,
which the generator has no way to rely on NOMAD to catch. This was a real
case, not hypothetical: `NXmicrostructure_score_config` had a field literally
named `name` holding a one-dimensional array of per-texture-component names
(one string per entry, deliberately — see
[nexus_definitions#428](https://github.com/FAIRmat-NFDI/nexus_definitions/pull/428),
rejected upstream because the array is intentional). That field has since
been renamed to `names` upstream, removing the collision at the source, but
the shape check stays as a general safeguard for any other such field.

Separately, when a field name collides with a same-class or ancestor
`SubSection` name, the field always gets `_quantity` regardless of shape.
This collision can't be resolved by overriding — `SubSection` and `Quantity`
are different NOMAD property kinds, and NOMAD rejects the combination outright.
See [Subsection names](#subsection-names) below for the full naming rules,
including the symmetric case where a named concept group conflicts with an
ancestor field.

### Subsection names

A group's Python attribute name is always derived from `node.name` — which
`NexusNode` populates with either the NXDL's explicit `name=` attribute, or
(when absent) the NeXus class stem in uppercase (e.g. `"USER"` for any `NXuser`).
The three `name_type` values differ only in *casing*, not in which name is
used:

- `name_type="specified"` (a fixed-name group, e.g. `instrument`): used as-is
  — NXDL convention already writes these in snake_case.
- `name_type="any"` (a variadic group; instances may use any actual HDF5
  name): `node.name` is lowercased. This covers both an anonymous
  group with no `name=` attribute at all (e.g. any `NXdetector` → `detector`)
  *and* an explicitly-named variadic group (e.g. `name="BIAS_SWEEP"` →
  `bias_sweep`).
- `name_type="partial"` (e.g. `peakPEAK`): used as-is, preserving the mixed
  case, so the lower-case fixed prefix and the upper-case user-chosen portion
  both stay visible in the generated code (consistent with the matching
  concept class name, e.g. `FitPeakPEAK`).

The `a_nexus_group(name=...)` annotation, separately, faithfully records what
NXDL actually declares: `None` only for a genuinely anonymous group (no
`name=` attribute at all), the literal NXDL name otherwise — so `name=None`
for any `NXuser`, but `name="BIAS_SWEEP"` for the explicitly-named variadic
group above, even though both get lower-cased the same way for the Python
attribute name.

**Exceptions — groups that get a `_group` suffix instead:**

**1. NOMAD BaseSection reserved names.**
A group literally named `name`, `datetime`, `lab_id`, or `description` always gets a
`_group` suffix (e.g. `name` → `name_group`). These four names are occupied structurally,
not optionally: `Object`, the universal root all generated classes derive from, itself
extends `basesections.BaseSection`, which defines exactly these four `Quantity` properties.
A `SubSection` can never override a same-named `Quantity` — they're different NOMAD
property *kinds*, which NOMAD rejects outright with `MetainfoError: Cannot inherit from
different property types.` So while any NXDL *field* may safely reuse one of these four
names (NOMAD allows same-kind quantity overriding), a *group* using one of them always
needs the suffix.

**2. Named concept groups that conflict with an ancestor field (symmetric inheritance
rule).**
When a named concept class defines a group whose name is already used as a field
(`Quantity`) on an ancestor class in the NeXus inheritance chain, the *group* gets a
`_group` suffix locally in that named concept class (e.g. `program_group` for a `program`
GROUP in a class that extends `NXprocess`, which already defines a `program` field). The
ancestor class is not modified — it keeps the unqualified name `program`. This is the
symmetric counterpart to the field rename rule: whichever concept is higher in the NeXus
inheritance chain keeps the unqualified name; the lower-level (more specific) concept is
renamed. The suffix is local to the named concept and does not propagate.

### Field-attribute quantities

Attributes that belong to a specific field (e.g. the `units` attribute of `data`) are
emitted as quantities with a double-underscore-separated name:

```python
data__units = Quantity(
    ...,
    a_nexus_attribute=NeXusAttribute(
        name="units",
        parent_field="data",
        ...
    ),
)
```

---

## Relation to existing schema

The generated `metainfo/` package co-exists with `nomad/schema_packages/schema.py`.
While we are still working on the new schema/parser, we do not touch the existing code path. Once the new NOMAD integration is complete and validated, we will deprecate and eventually remove `schema.py` and `parser.py`.

---

## Further reading

- [Learn > pynxtools > NOMAD integration](nomad-integration.md)
