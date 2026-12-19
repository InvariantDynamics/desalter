#!/usr/bin/env bash
# Build and run the DWSIM oracle case against an extracted DWSIM install.
# Expects the DWSIM .deb already extracted under /tmp/dwsim (see the
# oracle-regen workflow) and a .NET 8 runtime (DWSIM 9 targets .NET 6+;
# Mono cannot load it). Experimental: verified against CI runs.
set -euo pipefail

DWSIM_LIB=$(dirname "$(find /tmp/dwsim -name 'DWSIM.Automation.dll' | head -1)")
echo "DWSIM assemblies: $DWSIM_LIB"
OUT_DIR="$(pwd)/oracle/dwsim/out"
mkdir -p "$OUT_DIR"

export DWSIM_LIB
dotnet build oracle/dwsim/OracleCase.csproj -c Release -o /tmp/oraclecase-build

# DWSIM resolves its databases relative to the process working directory.
cp /tmp/oraclecase-build/OracleCase "$DWSIM_LIB/" 2>/dev/null || true
cp /tmp/oraclecase-build/OracleCase.dll "$DWSIM_LIB/"
cp /tmp/oraclecase-build/OracleCase.runtimeconfig.json "$DWSIM_LIB/" 2>/dev/null || true
cd "$DWSIM_LIB"
dotnet OracleCase.dll "$OUT_DIR"
