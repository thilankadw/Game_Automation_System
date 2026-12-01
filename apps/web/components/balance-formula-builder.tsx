"use client";

import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type DragEvent,
} from "react";

/** Values an operator can drag into the balance formula. */
const VALUE_TOKENS = [
  { token: "prev_balance", label: "prev balance" },
  { token: "balance", label: "balance" },
  { token: "bet", label: "bet" },
  { token: "win", label: "win" },
  { token: "prev_bet", label: "prev bet" },
  { token: "prev_win", label: "prev win" },
  { token: "is_freespin", label: "free spin" },
  { token: "prev_is_freespin", label: "prev free spin" },
  { token: "spin_number", label: "spin number" },
  { token: "prev_spin_number", label: "prev spin number" },
] as const;

/** Arithmetic operators offered by the builder. */
const OPERATOR_TOKENS = ["+", "-", "*", "/", "%", "(", ")"] as const;

const OPERATOR_LABELS: Record<string, string> = {
  "+": "+",
  "-": "−",
  "*": "×",
  "/": "÷",
  "%": "%",
  "(": "(",
  ")": ")",
};

/** Spellings accepted in typed formulas, mapped to canonical names. */
const VALUE_ALIASES: Record<string, string> = {
  bal: "balance",
  current_balance: "balance",
  previous_balance: "prev_balance",
  prev_bal: "prev_balance",
  last_balance: "prev_balance",
  current_win: "win",
  previous_win: "prev_win",
  last_win: "prev_win",
  current_bet: "bet",
  previous_bet: "prev_bet",
  last_bet: "prev_bet",
  freespin: "is_freespin",
  is_free_spin: "is_freespin",
  prev_freespin: "prev_is_freespin",
  previous_freespin: "prev_is_freespin",
};

const VALUE_NAMES = new Set<string>(
  VALUE_TOKENS.map(({ token }) => token),
);
const VALUE_LABELS = new Map<string, string>(
  VALUE_TOKENS.map(({ token, label }) => [token, label]),
);

const ASSIGNMENT_PREFIX = /^\s*(?:balance|bal|expected|expected_balance)\s*=\s*/i;
const SPACED_NAME = /\b(prev|previous|last|current)\s+(bal|balance|win|bet)\b/gi;
const OPERATOR_CHARACTERS = "+-*/%()";
const NUMBER_PATTERN = /^\d*\.?\d+/;
const NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]*/;

type DragSource =
  | { kind: "palette"; token: string }
  | { kind: "chip"; index: number };

export interface BalanceFormulaBuilderProps {
  value: string;
  onChange: (value: string) => void;
  /** Focus and select the typed formula when the form opens from a link. */
  focusOnMount?: boolean;
}

/**
 * Turn a formula into draggable tokens.
 *
 * Returns `null` when the formula uses syntax the visual builder does not
 * model, such as function calls or conditionals. The builder then falls back
 * to text-only editing instead of silently rewriting the rule.
 */
function tokenizeFormula(formula: string): string[] | null {
  const text = formula
    .trim()
    .replace(ASSIGNMENT_PREFIX, "")
    .replace(
      SPACED_NAME,
      (_match, prefix: string, name: string) =>
        `${prefix}_${name}`.toLowerCase(),
    );

  if (!text) {
    return [];
  }

  const tokens: string[] = [];
  let index = 0;

  while (index < text.length) {
    const rest = text.slice(index);
    const character = text[index];

    if (/\s/.test(character)) {
      index += 1;
      continue;
    }

    if (OPERATOR_CHARACTERS.includes(character)) {
      tokens.push(character);
      index += 1;
      continue;
    }

    const number = NUMBER_PATTERN.exec(rest);
    if (number) {
      tokens.push(number[0]);
      index += number[0].length;
      continue;
    }

    const name = NAME_PATTERN.exec(rest);
    if (!name) {
      return null;
    }

    const lowered = name[0].toLowerCase();
    const canonical = VALUE_ALIASES[lowered] ?? lowered;
    if (!VALUE_NAMES.has(canonical)) {
      return null;
    }

    tokens.push(canonical);
    index += name[0].length;
  }

  return tokens;
}

/** Return the chip label for a variable or operator token. */
function tokenLabel(token: string): string {
  return VALUE_LABELS.get(token) ?? OPERATOR_LABELS[token] ?? token;
}

/**
 * Visual balance formula editor with a draggable palette and expression canvas.
 *
 * Operators can drag values and operators into the expression, reorder chips,
 * or click a palette chip to append it. A plain text field stays available for
 * keyboard editing and for formulas that use advanced syntax such as
 * conditionals, which the visual builder cannot represent.
 */
export function BalanceFormulaBuilder({
  value,
  onChange,
  focusOnMount = false,
}: BalanceFormulaBuilderProps) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const tokens = useMemo(() => tokenizeFormula(value), [value]);
  const [numberDraft, setNumberDraft] = useState("");
  const [dragging, setDragging] = useState<DragSource | null>(null);
  const [dropIndex, setDropIndex] = useState<number | null>(null);

  useEffect(() => {
    if (!focusOnMount) {
      return;
    }

    // The dialog opens in its own effect, so wait for the browser to show it
    // before moving focus to the formula text field.
    const frame = requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    });

    return () => cancelAnimationFrame(frame);
  }, [focusOnMount]);

  const commit = (nextTokens: string[]) => {
    onChange(nextTokens.join(" "));
  };

  const appendToken = (token: string) => {
    if (tokens === null) {
      return;
    }
    commit([...tokens, token]);
  };

  const insertToken = (token: string, at: number) => {
    if (tokens === null) {
      return;
    }
    const next = [...tokens];
    next.splice(at, 0, token);
    commit(next);
  };

  const moveToken = (from: number, to: number) => {
    if (tokens === null) {
      return;
    }
    const next = [...tokens];
    const [moved] = next.splice(from, 1);
    next.splice(from < to ? to - 1 : to, 0, moved);
    commit(next);
  };

  const removeToken = (index: number) => {
    if (tokens === null) {
      return;
    }
    commit(tokens.filter((_, current) => current !== index));
  };

  const normalizedNumber = numberDraft.trim();
  const numberIsValid = /^\d*\.?\d+$/.test(normalizedNumber);

  const addNumber = () => {
    if (!numberIsValid) {
      return;
    }
    appendToken(normalizedNumber);
    setNumberDraft("");
  };

  const startPaletteDrag = (
    event: DragEvent<HTMLButtonElement>,
    token: string,
  ) => {
    setDragging({ kind: "palette", token });
    event.dataTransfer.effectAllowed = "copy";
    event.dataTransfer.setData("text/plain", tokenLabel(token));
  };

  const startChipDrag = (event: DragEvent<HTMLSpanElement>, index: number) => {
    setDragging({ kind: "chip", index });
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", tokenLabel(tokens?.[index] ?? ""));
  };

  const finishDrag = () => {
    setDragging(null);
    setDropIndex(null);
  };

  const dropAt = (
    event: DragEvent<HTMLElement>,
    index: number | null,
  ) => {
    event.preventDefault();
    event.stopPropagation();
    const source = dragging;
    finishDrag();

    if (!source) {
      return;
    }

    if (source.kind === "palette") {
      insertToken(source.token, index ?? (tokens?.length ?? 0));
      return;
    }

    if (source.index === index) {
      return;
    }

    moveToken(source.index, index ?? (tokens?.length ?? 0));
  };

  const canvasClassName = [
    "formula-canvas",
    dragging ? "is-drag-active" : "",
    dropIndex !== null ? "is-drop-target" : "",
    tokens === null ? "is-advanced" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="formula-builder">
      <div className="formula-builder-header">
        <span className="form-label">Balance check formula</span>
        <span className="formula-builder-mode">
          {tokens === null ? "Text only" : "Drag and drop"}
        </span>
      </div>

      <div
        aria-label="Formula expression"
        className={canvasClassName}
        onDragOver={(event) => {
          event.preventDefault();
          setDropIndex(null);
        }}
        onDrop={(event) => dropAt(event, null)}
        role="group"
      >
        {tokens === null ? (
          <p className="formula-canvas-empty">
            This formula uses advanced syntax. Edit it as text below, or{" "}
            <button
              className="formula-reset"
              onClick={() => onChange("")}
              type="button"
            >
              start over
            </button>
            .
          </p>
        ) : tokens.length === 0 ? (
          <p className="formula-canvas-empty">
            Drag values and operators here, or click one below.
          </p>
        ) : (
          tokens.map((token, index) => (
            <span
              className={`formula-chip${
                dropIndex === index ? " is-drop-target" : ""
              }`}
              draggable
              key={`${token}-${index}`}
              onDragEnd={finishDrag}
              onDragOver={(event) => {
                event.preventDefault();
                event.stopPropagation();
                setDropIndex(index);
              }}
              onDragStart={(event) => startChipDrag(event, index)}
              onDrop={(event) => dropAt(event, index)}
            >
              <span className="formula-chip-label">{tokenLabel(token)}</span>
              <button
                aria-label={`Remove ${tokenLabel(token)}`}
                className="formula-chip-remove"
                onClick={() => removeToken(index)}
                type="button"
              >
                ×
              </button>
            </span>
          ))
        )}
      </div>

      <div className="formula-palette">
        <div className="formula-palette-group">
          <span className="formula-palette-title">Values</span>
          <div className="formula-palette-chips">
            {VALUE_TOKENS.map(({ token, label }) => (
              <button
                className="formula-palette-chip"
                disabled={tokens === null}
                draggable={tokens !== null}
                key={token}
                onClick={() => appendToken(token)}
                onDragEnd={finishDrag}
                onDragStart={(event) => startPaletteDrag(event, token)}
                type="button"
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="formula-palette-group">
          <span className="formula-palette-title">Operators</span>
          <div className="formula-palette-chips">
            {OPERATOR_TOKENS.map((token) => (
              <button
                className="formula-palette-chip formula-palette-operator"
                disabled={tokens === null}
                draggable={tokens !== null}
                key={token}
                onClick={() => appendToken(token)}
                onDragEnd={finishDrag}
                onDragStart={(event) => startPaletteDrag(event, token)}
                type="button"
              >
                {OPERATOR_LABELS[token]}
              </button>
            ))}
          </div>
        </div>

        <div className="formula-palette-group">
          <span className="formula-palette-title">Number</span>
          <div className="formula-number-row">
            <input
              aria-label="Number to add to the formula"
              className="input"
              disabled={tokens === null}
              inputMode="decimal"
              onChange={(event) => setNumberDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  addNumber();
                }
              }}
              placeholder="0.01"
              value={numberDraft}
            />
            <button
              className="button button-ghost"
              disabled={tokens === null || !numberIsValid}
              onClick={addNumber}
              type="button"
            >
              Add
            </button>
          </div>
        </div>
      </div>

      <div className="formula-text">
        <label className="form-label" htmlFor={inputId}>
          Formula text
        </label>
        <input
          className="input"
          id={inputId}
          maxLength={512}
          onChange={(event) => onChange(event.target.value)}
          placeholder="prev_balance - bet + win"
          ref={inputRef}
          required
          spellCheck={false}
          type="text"
          value={value}
        />
      </div>

      <p className="form-hint">
        Drag a value or operator into the expression to append it, then drag
        chips to reorder. The text field accepts the same equation syntax and
        advanced rules such as conditionals.
      </p>
    </div>
  );
}
