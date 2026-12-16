export default function Machine({ m }: { m: boolean }) {
  return (
    <svg
      aria-hidden="true"
      className="twMachine"
      viewBox="0 0 220 90"
      strokeLinejoin="round"
    >
      <ellipse
        cx="110"
        cy="80"
        rx="103"
        ry="4"
        fill="var(--paint0)"
        opacity=".13"
      />
      <g stroke="var(--paint1)" strokeWidth="1.4" fill="var(--paint2)">
        <path d="M26 43H190V64H26Z" fill="var(--paint3)" />
        {!m ? (
          <>
            <path d="M9 10H144L159 27L138 51H43Z" fill="var(--paint4)" />
            <path d="M9 10H146L160 27L138 45H43L9 14Z" fill="var(--paint5)" />
            <path d="M7 8H149L155 14H7Z" fill="var(--paint6)" />
            {[34, 60, 86, 112, 138].map((x) => (
              <path
                key={x}
                d={"M" + x + " 15l10 27h6l-9 -27"}
                fill="var(--paint7)"
                stroke="var(--paint8)"
              />
            ))}
            <path d="M143 52L158 17H186L198 40H210V62H176Z" />
            <path d="M160 20H184L191 39H154Z" fill="var(--paint9)" />
            <path d="M162 21H178L155 36Z" fill="var(--paint10)" stroke="none" />
            <path
              d="M176 20V39M154 17H190"
              stroke="var(--paint11)"
              strokeWidth="4"
            />
            <path d="M17 46H127V62H17Z" />
            <path d="M76 49H120V60H76Z" fill="var(--paint12)" />
            <path d="M201 45h10v6h-10z" fill="var(--paint13)" />
          </>
        ) : (
          <>
            <path d="M5 38H69L97 53L106 48H160L171 61H102L78 68H5Z" />
            <path d="M5 37H61V46H5ZM12 49H43V61H12Z" fill="var(--paint14)" />
            <path d="M72 42L77 17H103L116 42V55H71Z" />
            <path d="M80 21H101L109 40H77Z" fill="var(--paint15)" />
            <path d="M81 22H98L78 35Z" fill="var(--paint16)" stroke="none" />
            <path
              d="M91 20V42M73 17H106"
              stroke="var(--paint17)"
              strokeWidth="4"
            />
            <path d="M127 45L143 39L189 64L185 71L145 51L120 61Z" />
            <path d="M143 34L187 56" stroke="var(--paint18)" strokeWidth="6" />
            <path
              d="M179 43L193 39L202 65L217 76H183L174 67Z"
              fill="var(--paint19)"
            />
            <path d="M181 46L187 66L215 76H181L175 65Z" fill="var(--paint8)" />
          </>
        )}
        <path
          d="M101 62V44H119V65M102 50H119M102 57H119"
          stroke="var(--paint20)"
          strokeWidth="2.5"
          fill="none"
        />
      </g>
      {(m ? [52, 143] : [51, 165]).map((x) => (
        <g key={x} transform={"translate(" + x + ",61)"}>
          <circle r="21" fill="var(--paint21)" />
          <circle
            r="19"
            stroke="var(--paint22)"
            strokeWidth="4"
            strokeDasharray="4 3"
            fill="var(--paint23)"
          />
          <circle r="12.5" fill="var(--paint24)" />
          <circle r="10" fill="var(--paint25)" />
          <circle
            r="7"
            stroke="var(--paint26)"
            strokeWidth="2"
            strokeDasharray="2 3"
            fill="var(--paint27)"
          />
          <circle r="4" fill="var(--paint28)" />
        </g>
      ))}
    </svg>
  );
}
