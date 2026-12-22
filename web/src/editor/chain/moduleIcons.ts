/**
 * Icons of the module picker's rows, by module type. The backend's registry knows nothing of
 * icons: a module without an entry here gets DEFAULT_MODULE_ICON, so a new backend module shows
 * up in the picker before it has an icon of its own.
 */

import {
  Activity,
  ArrowUpToLine,
  Layers,
  AudioLines,
  ArrowUpDown,
  Bell,
  Blocks,
  BrickWall,
  ChevronsDownUp,
  DoorClosed,
  Eraser,
  Flame,
  Grid2x2,
  Music,
  Rewind,
  Scissors,
  SlidersHorizontal,
  SlidersVertical,
  TrendingUp,
  Volume2,
  Wind,
  type LucideIcon,
} from "lucide-react";

export const DEFAULT_MODULE_ICON: LucideIcon = Blocks;

const ICONS: Record<string, LucideIcon> = {
  gain: Volume2,
  normalize: ArrowUpToLine,
  clipper: Scissors,
  fades: TrendingUp,
  reverse: Rewind,
  utility: SlidersHorizontal,
  eq: SlidersVertical,
  pitch: Music,
  compressor: ChevronsDownUp,
  gate: DoorClosed,
  de_esser: Wind,
  limiter: BrickWall,
  transient_shaper: Activity,
  saturation: Flame,
  bitcrusher: Grid2x2,
  de_noise: Eraser,
  ring_modulator: Bell,
  frequency_shifter: ArrowUpDown,
  comb_resonator: AudioLines,
  multiband_compressor: Layers,
};

export function moduleIcon(type: string): LucideIcon {
  return ICONS[type] ?? DEFAULT_MODULE_ICON;
}
