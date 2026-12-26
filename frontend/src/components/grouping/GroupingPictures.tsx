// The small drawn examples in the panel "Which photos go into one group?". They are part of
// the app and no photos of the user. Design: Levels-choice (design/archive/STATE.md).
import type { GroupingWay } from "@/lib/regroup";

interface Picture {
  size: number;
  sky: string;
  /** How far the clouds and the person stand from where they are in the first photo. */
  clouds: number;
  person: number;
  /** The same photo in warmer colours. */
  isEdited?: boolean;
}

const PHOTO: Picture = { size: 36, sky: "#c9dde8", clouds: 0, person: 0 };

const PICTURES: Record<GroupingWay, readonly Picture[]> = {
  look_alikes: [
    PHOTO,
    { ...PHOTO, size: 24 },
    { ...PHOTO, isEdited: true },
    { ...PHOTO, clouds: 12, person: 3 },
  ],
  look_alikes_and_bursts: [
    PHOTO,
    { ...PHOTO, isEdited: true },
    { ...PHOTO, clouds: 35, person: 12 },
    { ...PHOTO, sky: "#d6dfe2", clouds: 70, person: 118 },
  ],
};

function Lighthouse({ size, sky, clouds, person, isEdited = false }: Picture) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 60 300 300"
      preserveAspectRatio="xMidYMid slice"
      className="block flex-none rounded-[5px]"
    >
      <rect width="300" height="400" fill={sky} />
      <g transform={`translate(${clouds})`} fill="#eef4f7">
        <ellipse cx="60" cy="70" rx="42" ry="13" />
        <ellipse cx="190" cy="112" rx="34" ry="10" />
      </g>
      <path d="M0 300 80 250l70 34 80-46 70 40v122H0z" fill="#8fa98b" />
      <path d="M126 320 136 150h28l10 170z" fill="#e8e1d2" />
      <path d="M130 252h40l2 24h-44zM134 196h32l1.5 24h-35z" fill="#c4584a" />
      <rect x="130" y="126" width="40" height="26" rx="3" fill="#f3d98b" />
      <path d="M126 128 150 98l24 30z" fill="#7a3f35" />
      <path d="M0 330q150-34 300 0v70H0z" fill="#c9b27c" />
      <g transform={`translate(${person})`}>
        <circle cx="92" cy="322" r="9" fill="#e6b694" />
        <path d="M78 372c0-26 4-40 14-40s14 14 14 40z" fill="#3f6b86" />
      </g>
      {isEdited && <rect width="400" height="400" fill="#e08a2a" opacity=".28" />}
    </svg>
  );
}

export function GroupingPictures({ way }: { way: GroupingWay }) {
  return (
    <span aria-hidden="true" className="flex w-[154px] flex-none items-end gap-1">
      {PICTURES[way].map((picture, i) => (
        <Lighthouse key={i} {...picture} />
      ))}
    </span>
  );
}
