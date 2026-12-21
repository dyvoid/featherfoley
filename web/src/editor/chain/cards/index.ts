/**
 * Hand-built cards by module type. A module without one gets cards generated from its
 * schema (ModuleControls), e.g. effects wrapped later. The EQ's, the Clipper's and the dynamics
 * modules' cards come from the Studio, which owns the sound and the playhead they show.
 */

import type React from "react";
import { GainCard, NormalizeCard } from "./LevelCards";
import { DenoiseCard } from "./DenoiseCard";
import type { CardProps } from "./params";
import { PitchCard } from "./PitchCard";
import { SaturationCard } from "./SaturationCard";
import { FadesCard, ReverseCard, UtilityCard } from "./ShapeCards";
import { TransientCard } from "./TransientCard";

export type { CardProps } from "./params";

export const CARDS: Readonly<Record<string, React.FC<CardProps>>> = {
  gain: GainCard,
  normalize: NormalizeCard,
  fades: FadesCard,
  reverse: ReverseCard,
  utility: UtilityCard,
  pitch: PitchCard,
  transient_shaper: TransientCard,
  saturation: SaturationCard,
  de_noise: DenoiseCard,
};
