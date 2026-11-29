# flo2-calc-solve as an image: a helper of its own beside flo2-calc's, in the shape flo2's helper sandbox
# (ops/flo2-tool-sandbox) runs one container of per person and design. SymPy lives here and only here
# (dec:solving-ships-as-a-separate-helper-image-so-calc-stays-lean-and-exact): flo2-calc's own image is unchanged.
# Built from the repository's root, so flo2-calc is installed from the same commit:
#   docker build -f solve/Dockerfile -t flo2-calc-solve .
#   docker run --rm -i --network none --read-only --tmpfs /tmp --user 65534:65534 flo2-calc-solve
#
# PINNED, IN ONE PLACE EACH. flo2-calc's pins are its pyproject.toml's; flo2-calc-solve's (SymPy and its mpmath)
# are solve/pyproject.toml's. Nothing else is installed.
FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/
COPY skills/ ./skills/
COPY solve/pyproject.toml solve/README.md solve/LICENSE ./solve/
COPY solve/src/ ./solve/src/
RUN python -m venv /opt/flo2-calc-solve \
 && /opt/flo2-calc-solve/bin/pip install --no-cache-dir --disable-pip-version-check . ./solve \
 && /opt/flo2-calc-solve/bin/pip freeze --all

# Confined by the sandbox, not by itself: no network, a read-only root, user 65534, a memory cap. It writes no
# file: every record comes back inside its reply. SymPy's rearranging runs in a forked process of its own, so a
# rearrangement past the deadline is stopped and the server answers the next call.
#
# THE LIMITS ARE flo2.io's PROFILE, flo2-calc's (its Dockerfile and README, "Limits"): every number of a solve is
# flo2-calc's, and the 20 s deadline also stops SymPy.
FROM python:3.12-slim
COPY --from=build /opt/flo2-calc-solve /opt/flo2-calc-solve
ENV PATH=/opt/flo2-calc-solve/bin:$PATH HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FLO2_CALC_DEADLINE=20 FLO2_CALC_MAX_DIGITS=2000 FLO2_CALC_MAX_REPLY_BYTES=2097152 FLO2_CALC_MAX_ARRAY_BYTES=16777216 \
    FLO2_CALC_MAX_EXACT_ELEMENTS=4096 FLO2_CALC_MAX_ARRANGEMENTS=1000000 FLO2_CALC_MAX_SHAPLEY_FACTORS=12 \
    FLO2_CALC_MAX_PRIME_DIGITS=200 FLO2_CALC_MAX_FACTOR_DIGITS=40 \
    FLO2_CALC_MAX_ANSWER_CHARS=24000
RUN flo2-calc-solve --version
USER 65534:65534
WORKDIR /tmp
ENTRYPOINT ["flo2-calc-solve"]
