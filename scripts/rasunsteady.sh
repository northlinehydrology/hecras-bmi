#!/usr/bin/env bash
# Run HEC's Linux RasUnsteady on one preprocessed plan (inside an x86_64 Linux container).
# GEOMPRE=1 first runs HEC's Linux RasGeomPreprocess on the same tmp.hdf (same arguments as on Windows).
# SOLVE=0 stops after the geometry step.
# usage: rasunsteady.sh <engine dir> <project dir> <project name> <plan ##> <geom ##>
# Follows ras-commander's compute_plan_linux convention: io.* links, LF line endings, then
#   RasUnsteady <proj>.p##.tmp.hdf x##   (results are written into the tmp.hdf)
set -euo pipefail
eng=$1; dir=$2; name=$3; plan=$4; geom=$5
cd "$dir"
for f in "$name".b"$plan" "$name".x"$geom"; do sed -i 's/\r$//' "$f"; done
ln -sfn "$name.b$plan" io.b; ln -sfn "$name.x$geom" io.X; ln -sfn "$name.x$geom" io.x
for f in "$name".*; do s=${f#"$name".}; [ -e "io.$s" ] || ln -sfn "$f" "io.$s"; done
rm -f io.tmp.hdf
export LD_LIBRARY_PATH="$eng/libs:$eng/libs/mkl:$eng/libs/rhel_8"
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-1} MKL_NUM_THREADS=${MKL_NUM_THREADS:-1}
if [ "${GEOMPRE:-0}" = 1 ]; then
  "$eng/RasGeomPreprocess" "$name.p$plan.tmp.hdf" "x$geom" > "geompre_linux_$plan.log" 2>&1 || { echo "RasGeomPreprocess failed rc=$?"; tail -30 "geompre_linux_$plan.log"; exit 1; }
  echo "geometry preprocessed"
fi
[ "${SOLVE:-1}" = 1 ] || exit 0
start=$(date +%s.%N)
"$eng/RasUnsteady" "$name.p$plan.tmp.hdf" "x$geom" > "compute_linux_$plan.log" 2>&1 || { echo "RasUnsteady failed rc=$?"; tail -30 "compute_linux_$plan.log"; exit 1; }
end=$(date +%s.%N)
awk -v a="$start" -v b="$end" 'BEGIN{printf "seconds %.3f\n", b-a}'
