[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![](https://github.com/FAIRmat-NFDI/pynxtools/actions/workflows/pytest.yml/badge.svg)
![](https://github.com/FAIRmat-NFDI/pynxtools/actions/workflows/pylint.yml/badge.svg)
![](https://github.com/FAIRmat-NFDI/pynxtools/actions/workflows/publish.yml/badge.svg)
![](https://img.shields.io/pypi/pyversions/pynxtools)
![](https://img.shields.io/pypi/l/pynxtools)
![](https://img.shields.io/pypi/v/pynxtools)
[![Coverage Status](https://coveralls.io/repos/github/FAIRmat-NFDI/pynxtools/badge.svg?branch=main&kill_cache=1)](https://coveralls.io/github/FAIRmat-NFDI/pynxtools?branch=main)
[![DOI](https://joss.theoj.org/papers/10.21105/joss.10691/status.svg)](https://doi.org/10.21105/joss.10691)
[![REUSE status](https://api.reuse.software/badge/github.com/FAIRmat-NFDI/pynxtools)](https://api.reuse.software/info/github.com/FAIRmat-NFDI/pynxtools)

<table align="center">
<tr><td align="center" width="10000">

# <strong> pynxtools: FAIR data handling using NeXus </strong>
</td></tr></table>


`pynxtools` is an open-source Python package designed for making your experimental data FAIR. `pynxtools` is a parser for combining various instrument output formats and electronic lab notebook (ELN) formats into an HDF5 file according to NeXus application definitions.

Additionally, the software can be used as a plugin in the research data management system NOMAD for making experimental data searchable and publishable. NOMAD is developed by the FAIRmat consortium which is a consortium of the German National Research Data Infrastructure (NFDI).

We welcome contributions! See [contributing](https://fairmat-nfdi.github.io/pynxtools/tutorial/contributing.html) for guidelines on reporting bugs, requesting features, and submitting pull requests.

Read more in the [official documentation page](https://fairmat-nfdi.github.io/pynxtools/).

# How to cite this work

Shabih, S., Pielsticker, L., Dobener, F., Albino, A., Chang, T., Emminger, C., Ginzburg, L., Hildebrandt, R., Kühbach, M., Mozumder, R., Pincelli, T., Aeschlimann, M., Grundmann, M., Hetaba, W., Palma, C.-A., Rettig, L., Scheidgen, M., Brockhauser, S., Márquez Prieto, J. A., Draxl, C., Koch, C. T. & Weber, H. B. (2026). pynxtools: A Python framework for generating and validating NeXus files in experimental data workflows. Journal of Open Source Software, 11(126), 10691. https://doi.org/10.21105/joss.10691

# License

`pynxtools` is primarily licensed under Apache-2.0, with the NeXus-derived generated metainfo classes under LGPL-3.0-or-later, and a few files from other projects under MIT and BSD-3-Clause. Full license texts are in [`LICENSES/`](LICENSES/); see [Licensing](https://fairmat-nfdi.github.io/pynxtools/learn/pynxtools/licensing.html) for details. The project follows the [REUSE Software specification](https://reuse.software/).