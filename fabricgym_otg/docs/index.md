---
public: true
---
# Open Traffic Generator

`fabricgym-otg` registers workloads and a response model built on the Open
Traffic Generator (OTG) API. It adds an `otg` set of reporting roles so any
OTG-capable traffic generator can feed FabricGym's reports.

The plugin speaks only OTG, through the `snappi` client. It carries no vendor
specifics: point it at any OTG controller and the same workload and reports
apply.

The `otg.ccl_size_sweep` methodology runs a collective size sweep from an
experiment and reports it with `otg.ccl_sweep`. A site file's `plugins.otg`
block holds only the OTG server's `location` and `transport`; every other
setting is a run flag.
