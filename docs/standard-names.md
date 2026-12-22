# Standard names

hecras-bmi's variable names follow the CSDMS Standard Names rules: an object part, `__`, then a quantity part
(`cross_section_water__volume_flow_rate`). Units are never in the name; `get_var_units` gives them.

The CSDMS registry ([csdms/standard_names_registry](https://github.com/csdms/standard_names_registry), `names.txt`)
was last changed on 2016-08-03, at commit `7f971e5`. Most names here are not on it. They are new names built by
the same rules. `tests/data/csdms_names.txt` is a copy of the registry at that commit, and
`tests/test_standard_names.py` holds this page to the BMI: every name the BMI can return is listed here, each
passes the Standard Names pattern, and each row's status matches the registry.

Status `registry` means the name is on the registry; `new` means it is not. For a new name, the closest registry
name is given where one is close. The model variable is what HEC-RAS writes or reads: a dataset in the plan's
results HDF (under `Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series`, written `TS/` below),
the plan's geometry, or a series in the `.b##` or `.bc##`. Inputs are outputs too: `in, out` marks one. A plan
returns only the variables it has (a 1D plan has no cell variables; the met inputs need `[water_quality]`).

45 names: 7 on the registry, 38 new.

| BMI name | In/out | Units | Status | Closest registry name | Model variable | Meaning |
|---|---|---|---|---|---|---|
| `cross_section_water_surface__elevation` | out | m | new | `channel_water_surface__elevation` | `TS/Cross Sections/Water Surface` | Water surface at each cross section |
| `cross_section_water__volume_flow_rate` | out | m3 s-1 | new | `channel_water_x-section__volume_flow_rate` | `TS/Cross Sections/Flow` | Flow through each cross section |
| `cross_section_channel_water_flow__speed` | out | m s-1 | new | `channel_water_flow__speed` | `TS/Cross Sections/Velocity Channel` | Mean velocity in the main channel at each cross section |
| `cross_section_water__flow_volume` | out | m3 | new | `basin_outlet_water_x-section__time_integral_of_volume_flow_rate` | `TS/Cross Sections/Flow Volume Cumulative`, summed over updates | Water through each cross section since the run's start |
| `cross_section_water__flow_volume_last_update` | out | m3 | new | `basin_outlet_water_x-section__time_integral_of_volume_flow_rate` | `TS/Cross Sections/Flow Volume Cumulative` at the window's end | Water through each cross section over the last update |
| `cell_water_surface__elevation` | out | m | new | `land_surface_water_surface__elevation` | `TS/2D Flow Areas/<area>/Water Surface` | Water surface in each 2D cell |
| `cell_water__depth` | out | m | new | `land_surface_water__depth` | `Water Surface` less `Cells Minimum Elevation`, at least 0 | Water depth in each 2D cell above its lowest point |
| `cell_land_surface__minimum_elevation` | out | m | new | `land_surface__elevation` | Geometry `2D Flow Areas/<area>/Cells Minimum Elevation` | Lowest ground in each 2D cell; fixed |
| `cell_surface__area` | out | m2 | new | | Geometry `2D Flow Areas/<area>/Cells Surface Area` | Plan area of each 2D cell; fixed |
| `face_water_flow__normal_component_of_velocity` | out | m s-1 | new | | `TS/2D Flow Areas/<area>/Face Velocity` | Velocity across each 2D cell face, HEC-RAS's sign |
| `flow_area_water__volume` | out | m3 | new | | `TS/2D Flow Areas/<area>/Computations/Volume` | Water in each 2D flow area |
| `storage_area_water_surface__elevation` | out | m | new | | `TS/Storage Areas/<name>/Storage Area Variables`, `Stage` | Water surface in each storage area |
| `storage_area_water__volume` | out | m3 | new | | `TS/Storage Areas/<name>/Storage Area Variables`, `Volume` | Water in each storage area |
| `storage_area_water__net_inflow_volume_flow_rate` | out | m3 s-1 | new | `lake_water~incoming__volume_flow_rate` | `TS/Storage Areas/<name>/Storage Area Variables`, `Net Inflow` | Inflow less outflow of each storage area |
| `structure_water__volume_flow_rate` | out | m3 s-1 | new | | `Structure Variables` or `Bridge Variables` of each structure, `Total Flow` (else `Flow`) | Flow through each structure, HEC-RAS's sign |
| `structure_headwater_surface__elevation` | out | m | new | | `Structure Variables`, `Stage HW` | Water surface upstream of each structure |
| `structure_tailwater_surface__elevation` | out | m | new | | `Structure Variables`, `Stage TW` | Water surface downstream of each structure |
| `boundary_water__volume_flow_rate` | in, out | m3 s-1 | new | `channel_entrance_water_x-section__volume_flow_rate` | Flow hydrograph or lateral inflow series in the `.b##` (cfs), or a 2D line's in the plan HDF | Flow at each flow boundary; negative (a withdrawal) on laterals and internal 2D lines only |
| `boundary_water__volume` | out | m3 | new | | The boundary's series as written, integrated (trapezoid), summed over updates | Water each flow boundary put in since the run's start |
| `boundary_water__volume_last_update` | out | m3 | new | | The boundary's series as written, integrated (trapezoid) over the window | Water each flow boundary put in over the last update |
| `internal_line_water__inflow_volume_last_update` | out | m3 | new | | `TS/2D Flow Areas/<area>/Face Flow` through the line's cell faces, integrated (trapezoid) | Water an internal 2D line's cells took from the area's other cells over the last update; NaN for other flow boundaries |
| `boundary_water_surface__elevation` | in, out | m | new | `channel_water_surface__elevation` | Stage hydrograph in the `.b##` (feet) | Water surface at each stage boundary |
| `structure_gate__opening_height` | in, out | m | new | | Gate opening series in the `.b##` (feet) | Opening of each gate |
| `groundwater_interflow_water_table__elevation` | in, out | m | new | `land_subsurface_sat-zone_top__elevation` | Groundwater interflow stage series in the `.b##` (feet) | Groundwater stage behind each interflow, from which HEC-RAS computes the exchange |
| `groundwater_interflow_water__volume_flow_rate` | out | m3 s-1 | new | | `TS/Groundwater Interflow/<name>/Structure Variables`, `Flow` | HEC-RAS's Darcy flow, positive from the river or storage area into the ground |
| `groundwater_interflow_water__volume` | out | m3 | new | | That flow integrated (trapezoid) at each output, summed over updates | Water exchanged through each interflow since the run's start |
| `groundwater_interflow_water__volume_last_update` | out | m3 | new | | That flow integrated (trapezoid) at each output over the window | Water exchanged through each interflow over the last update |
| `atmosphere_water__precipitation_leq-volume_flux` | in, out | m s-1 | registry | | `Event Conditions/Meteorology/Precipitation` (gridded), each 2D cell's | Rain rate on each 2D cell; plans with gridded rain |
| `cell_water__added_volume_flow_rate` | in, out | m3 s-1 | new | | Written into the gridded precipitation over the cell's plan area | Water added to each 2D cell, on top of its rain |
| `cell_water__added_volume` | out | m3 | new | | The added depth as the plan HDF holds it, times the cell's area, summed over updates | Water added to each 2D cell since the run's start |
| `cell_water__added_volume_last_update` | out | m3 | new | | The added depth as the plan HDF holds it, times the cell's area, over the window | Water added to each 2D cell over the last update |
| `cell_water__precipitation_depth` | out | m | new | `atmosphere_water__domain_time_integral_of_precipitation_leq-volume_flux` | `TS/2D Flow Areas/<area>/Cell Cumulative Precipitation Depth`, summed over updates | Rain on each 2D cell since the run's start, added water included |
| `cell_water__precipitation_depth_last_update` | out | m | new | `atmosphere_water__one-day_time_integral_of_precipitation_leq-volume_flux` | `Cell Cumulative Precipitation Depth` over the window | Rain on each 2D cell over the last update, added water included |
| `cell_water__infiltration_depth` | out | m | new | `soil_surface_water__domain_time_integral_of_infiltration_volume_flux` | `TS/2D Flow Areas/<area>/Cell Cumulative Infiltration Depth`, summed over updates | Infiltration in each 2D cell since the run's start; plans with infiltration |
| `cell_water__infiltration_depth_last_update` | out | m | new | `soil_surface_water__time_integral_of_infiltration_volume_flux` | `Cell Cumulative Infiltration Depth` over the window | Infiltration in each 2D cell over the last update |
| `channel_water__temperature` | out | deg_C | registry | | Water quality engine's `Water Temperature` state at the window's end | Water temperature in each water quality cell |
| `channel_water__volume` | out | m3 | registry | | Water quality engine's binary output, `Volume` | Water in each water quality cell, as that engine has it |
| `channel_water_surface__area` | out | m2 | new | | Water quality engine's binary output, `Surface Area` | Water surface area of each water quality cell, as that engine has it |
| `boundary_water__temperature` | in, out | deg_C | new | `channel_water__temperature` | `Water Temperature at: <location>` series in the `.bc##` | Water temperature at each upstream end or lateral inflow |
| `atmosphere_bottom_air__temperature` | in, out | deg_C | registry | | `Air Temperature` series in the `.bc##` | Air temperature, per met dataset |
| `atmosphere_bottom_air_water~vapor__partial_pressure` | in, out | Pa | registry | | `Humidity` series in the `.bc##` (vapour pressure, mb) | Vapour pressure, per met dataset |
| `land_surface_radiation~incoming~shortwave__energy_flux` | in, out | W m-2 | registry | | `Short Wave` series in the `.bc##` | Incoming shortwave radiation, per met dataset |
| `atmosphere__cloud_cover_fraction` | in, out | 1 | new | | `Cloudiness` series in the `.bc##` | Cloud cover, 0 to 1, per met dataset |
| `atmosphere_bottom_air_flow__speed` | in, out | m s-1 | new | `atmosphere_bottom_air_flow__reference_height_speed` | `Wind Speed` series in the `.bc##` | Wind speed, per met dataset |
| `atmosphere_bottom_air__pressure` | in, out | Pa | registry | | `Barometric Pressure` series in the `.bc##` (mb) | Air pressure, per met dataset |
