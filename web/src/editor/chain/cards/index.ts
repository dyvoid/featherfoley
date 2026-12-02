/**
 * Hand-built cards by module type. A module without one gets cards generated from its
 * schema (ModuleControls), e.g. effects wrapped later. The EQ's and the Compressor's cards
 * come from the Studio, which owns the sound and the playhead they show.
 */

import type React from "react";
import { ClipperCard, GainCard, NormalizeCard } from "./LevelCards";
import type { CardProps } from "./params";
import { PitchCard } from "./PitchCard";
import { FadesCard, ReverseCard, UtilityCard } from "./ShapeCards";

export type { CardProps } from "./params";

export const CARDS: Readonly<Record<string, React.FC<CardProps>>> = {
  gain: GainCard,
  normalize: NormalizeCard,
  clipper: ClipperCard,
  fades: FadesCard,
  reverse: ReverseCard,
  utility: UtilityCard,
  pitch: PitchCard,
};
