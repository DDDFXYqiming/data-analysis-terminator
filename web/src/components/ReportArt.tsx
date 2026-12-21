import { memo } from "react";

// Decorative print patterns, independent of the figures in a report.
const inks = ["#426883", "#697f74", "#91644e", "#476a69", "#78687e", "#536080", "#98763f", "#8a5860"];
const blues = ["#325e82", "#537b98", "#416685"];

// A cut across the A echoes the sails in the panorama.
export function Wordmark() {
  return <svg aria-hidden="true" className="library-wordmark" viewBox="0 0 116 44" fill="currentColor">
    <path fillRule="evenodd" d="M2 2H18C33 2 41 10 41 21.6S33 42 18 42H2V2ZM10 9v26h8c9 0 14.6-5 14.6-13.2C32.6 14 27 9 18 9Z" />
    <path d="M40 42 57 2h8l17 40h-9L61 12 48.6 42Z" />
    <path d="M55 34 66 26l3.2 8Z" fill="var(--sky-line)" />
    <path d="M75 2h40l-3 7h-13v33h-8V9H78Z" />
  </svg>;
}

const sequence = (n: number) => Array.from({ length: n }, (_, i) => i);

function imprint(name: string) {
  let key = 0;
  for (const char of name) key = (Math.imul(key, 31) + char.charCodeAt(0)) >>> 0;
  return key;
}

function Pattern({ variant }: { variant: number }) {
  switch (variant) {
    case 0: return <>
      <circle cx="30" cy="18" r="13" fill="currentColor" />
      {sequence(9).map(i => <path key={i} d={`M0 ${30+i*3} Q16 ${44+i*3} 43 ${21+i*3}`} />)}
    </>;
    case 1: return <>
      {sequence(10).map(i => <circle key={i} cx={37-i*.8} cy="35" r={4+i*2.6} />)}
      <path fill="currentColor" d="M0 35H28A24 24 0 0 0 4 11H0Z" />
    </>;
    case 2: return <>
      <path fill="currentColor" d="M5 47 21 15V50H5Z" />
      {sequence(9).map(i => <path key={i} d={`M${21+i*3} 55V${15+i*2}l18 -14`} />)}
    </>;
    case 3: return <>
      {sequence(8).map(i => <path key={i} d={`M${6+i*2.7} 56V25a18 18 0 0 1 18 -18h22`} />)}
      <circle cx="35" cy="38" r="7" fill="currentColor" />
    </>;
    case 4: return <>
      <path d="M5 51V16L45 51Z" fill="currentColor" />
      {sequence(9).map(i => <path key={i} d={`M${7+i*4} 8v${9+i*3.5}`} />)}
    </>;
    case 5: return <>
      {sequence(11).map(i => <path key={i} d={`M3 ${7+i*3}C20 ${38+i*2} 30 ${-4+i*3} 45 ${22+i*3}`} />)}
      <circle cx="31" cy="10" r="4" fill="currentColor" />
    </>;
    case 6: return <>
      {sequence(8).map(i => <path key={i} d={`M${6+i*2.7} 50 45 ${-7+i*4}M${6+i*2.7} 50V${21+i*2.7}`} />)}
      <path d="M4 9H28L4 27Z" fill="currentColor" />
    </>;
    default: return <>
      {sequence(5).map(i => <path key={i} d={`M5 ${12+i*8}Q15 ${4+i*8} 24 ${12+i*8}T43 ${12+i*8}v3Q33 ${23+i*8} 24 ${15+i*8}T5 ${15+i*8}Z`} fill="currentColor" />)}
    </>;
  }
}

export const BookCover = memo(function BookCover({ name }: { name: string }) {
  const id = imprint(name);
  const index = (id >>> 4) % inks.length;
  // Shift half the ochre and plum covers to blue without changing their motifs.
  const coolVariant = index >= 6 && (id >>> 9) % 2 === 1;
  const ink = coolVariant ? blues[(id >>> 8) % blues.length] : inks[index];
  const reverse = !!(id & 8);
  return <span className="report-book" aria-hidden="true" style={{ color: ink }}>
    <svg viewBox="0 0 40 54" className="book-print">
      <rect width="40" height="54" fill={reverse ? ink : "#f8f6ef"} />
      {!reverse && <rect width="40" height="54" fill={ink} opacity=".13" />}
      <g className="book-motif" transform={id & 128 ? "translate(0 54) scale(1 -1)" : undefined} color={reverse ? "#f7f4e9" : ink} fill="none" stroke="currentColor" strokeWidth=".9">
        <Pattern variant={id % 8} />
      </g>
      <rect width="4" height="54" fill={ink} />
      <path d="M3 0V54" stroke="white" opacity=".3" />
      <path d="M5 0V54" stroke="black" opacity=".08" />
    </svg>
  </span>;
});

function Tree({ x, y, size = 1 }: { x: number; y: number; size?: number }) {
  return <path transform={`translate(${x} ${y}) scale(${size})`} d="M0 0v-6h-6l4-7h-3l5-11 5 11H2l4 7H0" stroke="currentColor" fill="currentColor" />;
}

function Scene({ name }: { name: string }) {
  switch (name) {
    case "stage": return <>
      <path d="M0 0H100V64H0Z" fill="currentColor" />
      <path d="M25 53V31a25 25 0 0 1 50 0v22Z" fill="#f5e5ce" />
      <path d="M13 0Q48 22 23 37L31 57H0V0M87 0Q52 22 77 37L69 57H100V0" fill="currentColor" />
      <g stroke="#f6e8d9" opacity=".58" fill="none">{sequence(5).map(i =>
        <path key={i} d={`M${2+i*3} 0Q${36+i} 27 ${7+i*3} 36L${13+i*3} 58M${98-i*3} 0Q${64-i} 27 ${93-i*3} 36L${87-i*3} 58`} />)}</g>
      <path d="M10 54H90M23 50H77M32 46H68" stroke="currentColor" strokeWidth="2" />
      <path d="M38 32q9-2 12-10 3 8 12 10-6 1-12-4-6 5-12 4" fill="currentColor" />
    </>;
    case "museum": return <>
      <path d="M10 26 50 6l40 20v4H10ZM14 48h72v4H14ZM9 54h82v4H9Z" fill="currentColor" />
      {sequence(6).map(i => <path key={i} d={`M${18+i*12} 30v18`} stroke="currentColor" strokeWidth="6" />)}
      <path d="M24 23 50 11l26 12ZM12 28H88" stroke="#f7f2e8" fill="none" />
    </>;
    case "care": return <>
      <circle cx="28" cy="29" r="21" fill="currentColor" opacity=".22" />
      <path d="M16 30h67Q79 49 57 51H42Q19 48 16 30M36 53H63V56H36Z" fill="currentColor" />
      <path d="M21 35H78M25 39H74" stroke="#f7f2e8" />
      <path d="M58 29 89 7M64 29 94 12M36 25C42 18 29 15 38 8M48 25C54 18 41 15 50 8" stroke="currentColor" strokeWidth="2.5" fill="none" />
    </>;
    case "cloud": return <>
      <path d="M0 47V32Q6 14 23 22C33-1 68 3 70 25Q91 19 100 38V60H0" fill="currentColor" opacity=".44" />
      <path d="M0 60V44Q14 31 29 37C37 20 62 25 66 42Q85 33 100 49V60" fill="currentColor" />
      <path d="M41 24 30 32 41 40M60 24 71 32 60 40M54 21 47 43" stroke="white" strokeWidth="3" fill="none" />
    </>;
    case "harbor": return <>
      <path d="M0 47H100V60H0M6 36H94L80 46H15ZM13 34V24H29V34Z" fill="currentColor" />
      <path d="M28 38V10H71L28 23M26 10 38 4 55 10M64 10V24" fill="none" stroke="currentColor" strokeWidth="2.4" />
      <path d="M37 26h16v8H37ZM55 24h17v10H55ZM74 26h14v8H74Z" fill="currentColor" opacity=".7" />
      <path d="M7 52h38m13 3h33m-60 2h13" stroke="white" />
    </>;
    case "wind": return <>
      <path d="M0 50Q30 31 63 46T100 43V60H0Z" fill="currentColor" />
      {["translate(36 20)", "translate(76 28) scale(.66)"].map(t => <g key={t} transform={t} fill="currentColor">
        <path d="M-1 0 1 0 2 31H-2Z" />
        <g className="wind-rotor">{[0,120,240].map(a=><path key={a} transform={`rotate(${a})`} d="M0 1Q-6-4 0-19L2 0Z" />)}</g>
      </g>)}
    </>;
    case "rail": return <>
      <path d="M0 29H100V60H0Z" fill="currentColor" opacity=".32" />
      <path d="M0 41H100M0 46H100M18 46V60M78 46V60" stroke="currentColor" strokeWidth="3" />
      <path d="M-4 20H62Q75 21 93 35Q96 39 89 39H-4Z" fill="currentColor" />
      <path d="M0 27H54M0 35H72" stroke="white" strokeWidth="2" /><path d="M59 24H69L80 30H61Z" fill="white" />
      <path d="M5 22H56" stroke="currentColor" strokeDasharray="2 8" strokeWidth="13" />
    </>;
    case "orchard": return <>
      {sequence(6).map(i=><path key={i} d={`M${-24+i*25} 63 L${38+i*6} 29`} stroke="currentColor" opacity=".48" strokeWidth="7" />)}
      {[13,33,59,87].map((x,i)=><g key={x} transform={`translate(${x} ${24+i%2*8})`}>
        <path d="M0 0V19" stroke="currentColor" strokeWidth="3" /><circle r="12" fill="currentColor" />
        <path d="M-5 0h3M1-6h3M3 5h3" stroke="#f8e0aa" strokeWidth="3" />
      </g>)}
    </>;
    default: return <>
      <path d="M0 45 33 8 70 45 87 26 100 40V60H0Z" fill="currentColor" opacity=".55" />
      <path d="M17 26 33 8 48 23 35 18 30 24 27 20Z" fill="white" />
      <path d="M0 46Q52 32 100 48V60H0Z" fill="currentColor" />
      <Tree x={13} y={51} size={1.3}/><Tree x={77} y={52} size={1.4}/><Tree x={91} y={53}/>
      <path d="M26 50 42 31 63 50ZM42 31 51 50" fill="#f9ecd2" stroke="currentColor" strokeWidth="1.5" />
    </>;
  }
}

export const StoryPrint = memo(function StoryPrint({name, ink}: {name: string; ink: string}) {
  const accent = name === "mock_story_wind" ? "#477b93" : ink;
  return <svg viewBox="0 0 100 60" className="story-print" aria-hidden="true" style={{color: accent}}>
    <rect width="100" height="60" fill="#faf6ec" />
    <rect width="100" height="60" fill="currentColor" opacity=".12" />
    <circle cx="74" cy="15" r="9" fill="#fffdf4" />
    <g className="story-scene"><Scene name={name.replace(/^mock_story_/, "")} /></g>
  </svg>;
});

// Fine contours fade into the page at both ends of the masthead.
export const Panorama = memo(function Panorama() {
  return <div className="report-panorama" aria-hidden="true">
    {/* The landscape stretches to fit the header. The sun keeps a square viewport. */}
    <svg className="report-sun" viewBox="0 0 48 48"><circle cx="24" cy="24" r="24" fill="#ce9170" opacity=".65" /></svg>
    <svg className="report-landscape" viewBox="0 0 800 104" preserveAspectRatio="none">
      <defs>
        <linearGradient id="print-veil">
          <stop stopColor="white" stopOpacity="0"/><stop offset=".18" stopColor="white"/>
          <stop offset=".78" stopColor="white"/><stop offset="1" stopColor="white" stopOpacity="0"/>
        </linearGradient>
        <mask id="print-window"><rect width="800" height="104" fill="url(#print-veil)"/></mask>
      </defs>
      <g mask="url(#print-window)">
        <g fill="currentColor">
          <path opacity=".10" d="M0 66 69 50 142 65 226 50 253 53 342 30 413 51 458 45 525 57 583 39 615 43 680 17 760 55 800 41V84H0Z"/>
          <path opacity=".14" d="M0 70 79 61 122 63 219 34 253 45 267 42 319 61 357 54 413 65 505 61 568 50 611 54 669 38 721 48 800 40V82H0Z"/>
        </g>
        <g fill="none" stroke="currentColor" strokeWidth=".86">
          {sequence(15).map(i=><path key={i} opacity={.18+i*.017} transform={`translate(0 ${i*2.1}) scale(1 ${1-i*.024})`}
            d="M0 76Q82 55 126 65C153 71 187 34 219 34S301 72 348 62Q390 54 427 67T538 60Q579 46 615 53C654 60 668 16 740 39T800 54" />)}
          {sequence(14).map(i=><path key={i} opacity={.15+i*.024} transform={`translate(0 ${i*2.6}) scale(1 ${1-i*.029})`}
            d="M0 80C65 75 98 34 166 54S238 53 282 60C334 68 333 79 406 82M512 80C558 81 634 41 694 56S747 50 800 39"/>)}
          {sequence(44).map(i=><path key={i} d={`M${(i*119)%760} ${84+i%7*2.6}h${12+(i*67)%92}`} opacity=".28" />)}
        </g>
        <g className="report-sail" fill="currentColor">
          <path d="M438 83h31l-6 4h-19ZM455 80V55l-13 25Z" /><path d="M457 62v18h9Z" opacity=".5" />
        </g>
        <g className="report-birds" fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round">
          <path d="M398 24q5 0 8 4 2-5 8-6M422 17q3 0 5 2 2-3 5-3M434 32q4-1 6 2 2-4 6-4" />
        </g>
      </g>
    </svg>
  </div>;
});
