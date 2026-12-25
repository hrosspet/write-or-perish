import React, { useCallback, useEffect, useRef, useState } from "react";
import { useTheme } from "../contexts/ThemeContext";

/**
 * One sentence of the person's as a picture (YEAR_V1, A.232). They choose
 * it among their own words on the page, may shorten or change it, and save
 * or share the file themselves. Drawn here, in the browser: no request is
 * made and the server never learns which sentence it was. On it stand the
 * sentence and the year, nothing else.
 */
const WIDTH = 1080;
const HEIGHT = 1350;
const MARGIN = 130;
const LINE = 1.28;
export const MAX_SENTENCE = 280;
const COLOURS = {
  dark: { ground: "#0e0d0b", words: "#ede8dd", year: "#c4956a" },
  light: { ground: "#f5efe4", words: "#1f1c17", year: "#a87547" },
};

// Chinese and Japanese stand without spaces and break between any two
// signs, but no line begins with a closing mark.
const SIGN = "[\\u2e80-\\u9fff\\uf900-\\ufaff\\uff00-\\uffef\\u{20000}-\\u{3ffff}]";
const CLOSING = "[\\u3001\\u3002\\u300d\\u300f\\u3011\\u30fc\\uff01\\uff09\\uff0c\\uff0e\\uff1a\\uff1b\\uff1f]";
const PIECE = new RegExp(`${SIGN}${CLOSING}*|[^]`, "gu");
const WITH_SIGNS = new RegExp(SIGN, "u");

/** A word in the pieces between which a line may break. */
function piecesOf(word) {
  if (!WITH_SIGNS.test(word)) return [word];
  const pieces = [];
  let plain = "";
  (word.match(PIECE) || []).forEach((piece) => {
    if (WITH_SIGNS.test(piece)) {
      if (plain) pieces.push(plain);
      plain = "";
      pieces.push(piece);
    } else {
      plain += piece;
    }
  });
  return plain ? [...pieces, plain] : pieces;
}

/** *text* in lines no wider than *width* by *measure*. *anywhere*: a word
 * that is wider than a line by itself is broken inside. */
export function linesOf(text, width, measure, anywhere = false) {
  const lines = [];
  text.trim().split(/\n+/).forEach((paragraph) => {
    let line = "";
    const add = (piece, space) => {
      const longer = line && space ? `${line} ${piece}` : line + piece;
      if (line && measure(longer) > width) {
        lines.push(line);
        line = piece;
      } else {
        line = longer;
      }
    };
    paragraph.split(/\s+/).forEach((word) => {
      const broken = anywhere && measure(word) > width;
      (broken ? Array.from(word) : piecesOf(word)).forEach((piece, i) => add(piece, i === 0));
    });
    if (line) lines.push(line);
  });
  return lines;
}

/** The largest size at which the sentence stands in the picture. */
function fit(ctx, text) {
  const width = WIDTH - 2 * MARGIN;
  const measure = (s) => ctx.measureText(s).width;
  let lines = [];
  let size = 104;
  for (; size >= 40; size -= 4) {
    ctx.font = `300 ${size}px "Cormorant Garamond", Georgia, serif`;
    lines = linesOf(text, width, measure);
    if (lines.length * size * LINE <= HEIGHT - 4 * MARGIN
        && Math.max(...lines.map(measure)) <= width) break;
  }
  if (size < 40) lines = linesOf(text, width, measure, true);
  return { size: Math.max(size, 40), lines };
}

function draw(canvas, text, year, colours) {
  const ctx = canvas.getContext && canvas.getContext("2d");
  if (!ctx) return;
  ctx.fillStyle = colours.ground;
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
  ctx.textBaseline = "alphabetic";
  if (text.trim()) {
    const { size, lines } = fit(ctx, text);
    ctx.fillStyle = colours.words;
    const top = (HEIGHT - lines.length * size * LINE) / 2;
    lines.forEach((line, i) => ctx.fillText(line, MARGIN, top + size + i * size * LINE));
  }
  ctx.font = '300 56px "Cormorant Garamond", Georgia, serif';
  ctx.fillStyle = colours.year;
  ctx.fillText(String(year), MARGIN, HEIGHT - MARGIN);
}

function canShareFiles() {
  try {
    return !!(navigator.canShare && navigator.canShare({
      files: [new File(["x"], "x.png", { type: "image/png" })],
    }));
  } catch (e) {
    return false;
  }
}

export default function YearPicture({ year, sentences }) {
  const { theme } = useTheme();
  const canvasRef = useRef(null);
  const fieldRef = useRef(null);
  const [choosing, setChoosing] = useState(true);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState("");
  const [shares] = useState(canShareFiles);

  useEffect(() => {
    let current = true;
    const paint = () => {
      if (current && canvasRef.current) {
        draw(canvasRef.current, text, year, COLOURS[theme === "light" ? "light" : "dark"]);
      }
    };
    paint();
    // Drawn again once the letters are there: a canvas does not wait.
    if (document.fonts && document.fonts.load) {
      document.fonts.load('300 40px "Cormorant Garamond"').then(paint, () => {});
    }
    return () => { current = false; };
  }, [text, year, theme, choosing]);

  const choose = (sentence) => {
    setText(sentence.slice(0, MAX_SENTENCE));
    setProblem("");
    setChoosing(false);
  };

  useEffect(() => {
    if (!choosing && fieldRef.current) fieldRef.current.focus({ preventScroll: true });
  }, [choosing]);

  const file = useCallback(() => new Promise((resolve, reject) => {
    canvasRef.current.toBlob((blob) => (blob
      ? resolve(new File([blob], `${year}.png`, { type: "image/png" }))
      : reject(new Error("no picture"))), "image/png");
  }), [year]);

  const save = async () => {
    setProblem("");
    try {
      const url = URL.createObjectURL(await file());
      const a = document.createElement("a");
      a.href = url;
      a.download = `${year}.png`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) {
      setProblem("The picture could not be saved in this browser.");
    }
  };

  const share = async () => {
    setProblem("");
    try {
      await navigator.share({ files: [await file()] });
    } catch (e) {
      // Closing the share sheet is no failure.
      if (!e || e.name !== "AbortError") {
        setProblem("The picture could not be shared from this browser. You can save it.");
      }
    }
  };

  return (
    <>
      <p className="year-lead">
        Choose one of your sentences, or write your own. The picture is made in this browser and
        holds the sentence and the year, nothing else. Nobody gets it unless you send it.
      </p>
      {choosing ? (
        <>
          <ul className="year-choice">
            {sentences.map((s) => (
              <li key={s}><button type="button" onClick={() => choose(s)}>{s}</button></li>
            ))}
          </ul>
          <button type="button" className="year-link" onClick={() => choose("")}>Write your own</button>
        </>
      ) : (
        <div className="year-picture">
          <canvas ref={canvasRef} width={WIDTH} height={HEIGHT} role="img"
                  aria-label={text.trim() ? `Picture: ${text.trim()} ${year}` : `Picture: ${year}`} />
          <div>
            <label htmlFor="year-sentence">Your sentence</label>
            <textarea id="year-sentence" ref={fieldRef} value={text} maxLength={MAX_SENTENCE}
                      onChange={(e) => setText(e.target.value)} />
            <div className="year-buttons">
              <button type="button" className="year-button" disabled={!text.trim()} onClick={save}>
                Save the picture
              </button>
              {shares && (
                <button type="button" className="year-button year-button-quiet" disabled={!text.trim()} onClick={share}>
                  Share it
                </button>
              )}
              <button type="button" className="year-link" onClick={() => setChoosing(true)}>
                Choose another sentence
              </button>
            </div>
            {problem && <p role="alert">{problem}</p>}
          </div>
        </div>
      )}
    </>
  );
}
