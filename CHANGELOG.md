# Changelog

## Unreleased

First version, in development.

- `HecRasBmi`: HEC-RAS unsteady flow (1D, 2D or both) under BMI 2.0, stepped one window at a time through HEC-RAS's
  restart files, every value in SI.
- Cross sections: water surface, flow, channel velocity, and RAS's cumulative flow volume (since the start and over
  the last update).
- 2D flow areas as one unstructured grid: cell water surface and depth, face velocity, each area's volume.
- Flow boundaries as an input (a constant flow over each update), with the water each put in.
- Storage areas (water surface, volume, net inflow) and structures (flow, headwater and tailwater) for models
  linking 1D rivers to 2D and storage areas.
- Lateral and uniform lateral inflows as flow boundaries.
- HEC-RAS's detailed computation log off in each window (over 100 MB a window for a linked model).
- `keep_results`, to keep each window's results.
- HEC's Linux engine run natively on Linux x86-64 or through Docker elsewhere.
