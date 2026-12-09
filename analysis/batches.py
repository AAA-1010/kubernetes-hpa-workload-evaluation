"""Which testbed-B runs each analysis may pool (revision 4).

Several revision-4 batches reuse the configuration and workload names of the
earlier batches. Some were planned as further repetitions of an earlier batch
and are pooled with it (runs 4-10 of the request types, slow start and trace in
r4_explore; runs 3-5 of the 60-minute runs in r4_long; runs 6-10 of eight fixed
pods and of the pre-stop delay in r4_equiv). Others must never be pooled:

  pilots and calibrations   checks before a batch, not used in the article
                            (docs/revision4.md, "Pilots", and the TeaStore
                            calibrations);
  r4_bridge, r4_k8s135      the main experiment repeated on the rebuilt
                            clusters (runs 11-13) and on Kubernetes v1.35.11;
                            analysed against aws_main in their own scripts
                            (equivalence.py, k8s_version.py).

An analysis that selects runs by configuration and workload only, without
naming a batch, uses study_runs() first.
"""

import pandas as pd

PILOTS = {"r4_pilot", "r4_pilot2", "r4_ts_pilot", "r4_ts_pilot2", "r4_ts_cal", "r4_ts_cal2"}
SEPARATE = {"r4_bridge", "r4_k8s135"}


def study_runs(runs: pd.DataFrame) -> pd.DataFrame:
    """Runs that may be pooled by configuration and workload."""
    if "batch" not in runs:
        return runs
    return runs[~runs["batch"].isin(PILOTS | SEPARATE)]
