import Lake
open Lake DSL

package foreverBrainProofs

@[default_target]
lean_lib ForeverBrainProofs where
  roots := #[
    `TwoRingIsolation,
    `BitemporalLineage,
    `StewardReversibility,
    `ThreeRingIsolation,
    `ProudotterCapSafety,
    `WalkingIPAirlock,
    `MicroduckNoGoSafety
  ]
