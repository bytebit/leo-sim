# LEO-Sim: single-machine, multi-fidelity simulator for LEO mega-constellation networks.
# P3 is Python-standard-library only; P1/P2 need numpy, pandas, matplotlib, PyYAML, sgp4, pytest.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg

WORKDIR /opt/leo-sim

# Dependencies first (keeps this layer cached when only code/data change).
COPY P1/requirements.txt /tmp/requirements.txt
RUN python3 -m pip install --no-cache-dir --upgrade pip \
 && python3 -m pip install --no-cache-dir -r /tmp/requirements.txt

# Repository. The frozen TLE/SATCAT snapshots are included, so the experiments run offline.
COPY . /opt/leo-sim

# Smoke test at build time: the three test suites must pass (about 20 s).
RUN (cd P1 && python3 -m pytest -q) \
 && (cd P2 && python3 -m pytest -q) \
 && (cd P3 && python3 -m pytest -q)

# Interactive shell by default; override the command to run one experiment, e.g.
#   docker run --rm leo-sim bash -lc "cd P2 && python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --outdir /tmp/s1"
#   docker run --rm -it -p 8765:8765 leo-sim python3 -m leo_p3.webapp --host 0.0.0.0 --port 8765
CMD ["/bin/bash"]
