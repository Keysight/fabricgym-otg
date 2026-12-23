"""The ccl workload's plugin namespace, apart from anything that needs snappi.

The report side (sources, report) keys its artifacts by it and must load
without snappi, so it does not import the runner to get it.
"""

NAMESPACE = "otg.ccl"
