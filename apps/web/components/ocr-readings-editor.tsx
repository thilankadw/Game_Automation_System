"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState, useTransition } from "react";

import { Modal } from "@/components/modal";
import {
  deleteOcrReadingAction,
  restoreOcrReadingAction,
  updateOcrReadingAction,
  updateOcrSessionBetAction,
} from "@/lib/actions";
import type {
  OcrBalanceCheck,
  OcrBalanceCheckItem,
  OcrDeletedSpinReading,
  OcrSpinReading,
} from "@/lib/api";
import { formatAmount, formatDateTime, formatNumber } from "@/lib/format";

/**
 * Browser preference that skips the delete confirmation dialog.
 *
 * Stored per browser instead of per session so an operator correcting one
 * run does not have to dismiss the same dialog for every spin.
 */
const SKIP_CONFIRM_KEY = "game-automation:ocr-skip-delete-confirm";

export interface OcrReadingsEditorProps {
  apiBaseUrl: string;
  gameId: number;
  sessionId: string;
  readings: OcrSpinReading[];
  deletedReadings: OcrDeletedSpinReading[];
  balanceCheck: OcrBalanceCheck | null;
  /** Number of active readings in the whole session, across every page. */
  totalReadings: number;
}

/** Render a stored amount with two decimals, or blank when it is unknown. */
function toInputValue(value: number | null): string {
  return value === null ? "" : value.toFixed(2);
}

/**
 * Convert an amount input into a value the API can store.
 *
 * Returns `null` for a blank input and `undefined` for text that is not a
 * non-negative number.
 */
function parseAmount(value: string): number | null | undefined {
  const trimmed = value.trim().replace(",", ".");
  if (!trimmed) {
    return null;
  }

  const parsed = Number(trimmed);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : undefined;
}

interface ReadingRowProps {
  apiBaseUrl: string;
  gameId: number;
  reading: OcrSpinReading;
  check: OcrBalanceCheckItem | undefined;
  onRequestDelete: (reading: OcrSpinReading) => void;
  /**
   * Session-wide bet applied by the editor.
   *
   * The version increments with every bulk apply so rows replace their local
   * bet draft even though the component keeps its state across refreshes.
   */
  betSync: { value: string; version: number };
}

/**
 * One editable reading row with per-row save state.
 *
 * Keeping the draft state inside the row means saving one spin never
 * overwrites corrections that are still open on another row.
 */
function ReadingRow({
  apiBaseUrl,
  gameId,
  reading,
  check,
  onRequestDelete,
  betSync,
}: ReadingRowProps) {
  const router = useRouter();
  const [balance, setBalance] = useState(toInputValue(reading.balance));
  const [bet, setBet] = useState(toInputValue(reading.bet));
  const [win, setWin] = useState(toInputValue(reading.win));
  const [isFreespin, setIsFreespin] = useState(reading.is_freespin);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [isSaving, startSaveTransition] = useTransition();

  useEffect(() => {
    if (betSync.version === 0) {
      return;
    }

    setBet(betSync.value);
    setSaved(false);
  }, [betSync.version, betSync.value]);

  const save = () => {
    const nextBalance = parseAmount(balance);
    const nextBet = parseAmount(bet);
    const nextWin = parseAmount(win);

    if (
      nextBalance === undefined ||
      nextBet === undefined ||
      nextWin === undefined
    ) {
      setError("Balance, bet, and win must be zero or more.");
      setSaved(false);
      return;
    }

    setError(null);
    setSaved(false);
    startSaveTransition(async () => {
      const result = await updateOcrReadingAction(gameId, reading.id, {
        balance: nextBalance,
        bet: nextBet,
        win: nextWin,
        is_freespin: isFreespin,
      });

      if (!result.ok) {
        setError(result.error);
        return;
      }

      setSaved(true);
      router.refresh();
    });
  };

  const spinLabel = `spin ${formatNumber(reading.spin_number)}`;
  const expectedBalance = check?.expected_balance ?? null;
  const checkTone =
    check?.status === "mismatch"
      ? "badge badge-danger"
      : check?.status === "match"
        ? "badge badge-success"
        : "badge badge-muted";
  const checkLabel =
    check?.status === "mismatch"
      ? "Mismatch"
      : check?.status === "match"
        ? "Match"
        : "N/A";
  const checkTitle =
    check?.message ??
    (check?.status === "match"
      ? `Balance matches the expected ${formatAmount(expectedBalance)}.`
      : undefined);

  return (
    <>
      <tr className={check?.status === "mismatch" ? "ocr-row-mismatch" : undefined}>
        <td className="numeric table-primary">
          {formatNumber(reading.spin_number)}
        </td>
        <td className="numeric">
          <input
            aria-label={`Balance for ${spinLabel}`}
            className="input input-amount"
            inputMode="decimal"
            min="0"
            onChange={(event) => {
              setBalance(event.target.value);
              setSaved(false);
            }}
            placeholder="-"
            step="0.01"
            title={reading.balance_text ?? undefined}
            type="number"
            value={balance}
          />
        </td>
        <td className="numeric">
          <input
            aria-label={`Bet for ${spinLabel}`}
            className="input input-amount"
            inputMode="decimal"
            min="0"
            onChange={(event) => {
              setBet(event.target.value);
              setSaved(false);
            }}
            placeholder="-"
            step="0.01"
            title={reading.bet_text ?? undefined}
            type="number"
            value={bet}
          />
        </td>
        <td className="numeric">
          <input
            aria-label={`Win for ${spinLabel}`}
            className="input input-amount"
            inputMode="decimal"
            min="0"
            onChange={(event) => {
              setWin(event.target.value);
              setSaved(false);
            }}
            placeholder="-"
            step="0.01"
            title={reading.win_text ?? undefined}
            type="number"
            value={win}
          />
        </td>
        <td className="numeric ocr-expected-cell" title={checkTitle}>
          {formatAmount(expectedBalance)}
        </td>
        <td>
          {check ? (
            <span className={checkTone} title={checkTitle}>
              {checkLabel}
            </span>
          ) : (
            <span className="ocr-session">-</span>
          )}
        </td>
        <td>
          <div className="ocr-toggle-cell">
            <button
              aria-checked={isFreespin}
              aria-label={`Free spin for ${spinLabel}`}
              className="toggle"
              onClick={() => {
                setIsFreespin((current) => !current);
                setSaved(false);
              }}
              role="switch"
              type="button"
            >
              <span aria-hidden="true" className="toggle-thumb" />
            </button>
            <span
              className={
                isFreespin
                  ? "ocr-toggle-label ocr-toggle-label-on"
                  : "ocr-toggle-label"
              }
            >
              {isFreespin ? "FS" : "No"}
            </span>
          </div>
        </td>
        <td>
          <a
            className="ocr-frame-link"
            href={`${apiBaseUrl}${reading.screenshot_path}`}
            rel="noreferrer"
            target="_blank"
          >
            Open
          </a>
        </td>
        <td className="table-actions">
          <div className="ocr-save-cell">
            {saved ? <span className="ocr-save-indicator">Saved</span> : null}
            <button
              className="button button-sm button-primary"
              disabled={isSaving}
              onClick={save}
              type="button"
            >
              {isSaving ? "Saving..." : "Save"}
            </button>
            <button
              aria-label={`Delete ${spinLabel}`}
              className="button button-sm button-danger"
              disabled={isSaving}
              onClick={() => onRequestDelete(reading)}
              type="button"
            >
              Delete
            </button>
          </div>
        </td>
      </tr>
      {error ? (
        <tr className="ocr-edit-error-row">
          <td colSpan={9}>
            <p className="form-error" role="alert">
              {error}
            </p>
          </td>
        </tr>
      ) : null}
    </>
  );
}

/**
 * Renders editable balance, bet, win, and free-spin values for a session.
 *
 * Each row saves independently so a single correction does not resubmit the
 * rest of the page. Deletion is confirmed once through a shared dialog unless
 * the operator disabled that prompt, and every delete can be undone from the
 * recently deleted list.
 */
export function OcrReadingsEditor({
  apiBaseUrl,
  gameId,
  sessionId,
  readings,
  deletedReadings,
  balanceCheck,
  totalReadings,
}: OcrReadingsEditorProps) {
  const router = useRouter();

  // Show the bet shared by the visible page so an operator can see the
  // current value without opening every row.
  const sharedBet =
    readings.length > 0 &&
    readings[0].bet !== null &&
    readings.every((reading) => reading.bet === readings[0].bet)
      ? toInputValue(readings[0].bet)
      : null;

  const [skipConfirm, setSkipConfirm] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<OcrSpinReading | null>(
    null,
  );
  const [dontAskAgain, setDontAskAgain] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [restoringId, setRestoringId] = useState<number | null>(null);
  const [isDeleting, startDeleteTransition] = useTransition();
  const [isRestoring, startRestoreTransition] = useTransition();
  const [bulkBet, setBulkBet] = useState(() => sharedBet ?? "");
  const [bulkBetError, setBulkBetError] = useState<string | null>(null);
  const [bulkBetMessage, setBulkBetMessage] = useState<string | null>(null);
  const [bulkBetSync, setBulkBetSync] = useState({ value: "", version: 0 });
  const [isBulkSaving, startBulkSaveTransition] = useTransition();

  useEffect(() => {
    try {
      setSkipConfirm(window.localStorage.getItem(SKIP_CONFIRM_KEY) === "1");
    } catch {
      // Storage can be unavailable in private modes; keep prompting instead.
    }
  }, []);

  const rememberSkipConfirm = useCallback((skip: boolean) => {
    setSkipConfirm(skip);
    try {
      window.localStorage.setItem(SKIP_CONFIRM_KEY, skip ? "1" : "0");
    } catch {
      // The in-memory preference still applies for this page view.
    }
  }, []);

  const deleteReading = useCallback(
    (reading: OcrSpinReading, remember: boolean) => {
      setDeleteError(null);
      setRestoreError(null);
      startDeleteTransition(async () => {
        const result = await deleteOcrReadingAction(
          gameId,
          sessionId,
          reading.id,
        );

        if (!result.ok) {
          setDeleteError(result.error);
          return;
        }

        if (remember) {
          rememberSkipConfirm(true);
        }

        setDeleteTarget(null);
        setDontAskAgain(false);
        router.refresh();
      });
    },
    [gameId, rememberSkipConfirm, router, sessionId],
  );

  const requestDelete = (reading: OcrSpinReading) => {
    setDeleteError(null);
    setRestoreError(null);

    if (skipConfirm) {
      deleteReading(reading, false);
      return;
    }

    setDontAskAgain(false);
    setDeleteTarget(reading);
  };

  const closeDelete = () => {
    if (isDeleting) {
      return;
    }
    setDeleteTarget(null);
    setDontAskAgain(false);
    setDeleteError(null);
  };

  const restoreReading = (reading: OcrDeletedSpinReading) => {
    setRestoreError(null);
    setDeleteError(null);
    setRestoringId(reading.id);
    startRestoreTransition(async () => {
      const result = await restoreOcrReadingAction(
        gameId,
        sessionId,
        reading.id,
      );

      if (!result.ok) {
        setRestoreError(result.error);
        setRestoringId(null);
        return;
      }

      setRestoringId(null);
      router.refresh();
    });
  };

  const deleteLabel = deleteTarget
    ? `spin ${formatNumber(deleteTarget.spin_number)}`
    : "this spin";
  const undoLabel =
    deletedReadings.length === 1
      ? "1 deleted spin"
      : `${deletedReadings.length} deleted spins`;
  const checkByReading = new Map(
    (balanceCheck?.items ?? []).map((item) => [item.reading_id, item]),
  );
  const hasMismatches =
    balanceCheck !== null && balanceCheck.mismatched_count > 0;
  const checkTitle =
    balanceCheck === null
      ? "Balance check unavailable"
      : hasMismatches
        ? `${formatNumber(balanceCheck.mismatched_count)} balance mismatch${
            balanceCheck.mismatched_count === 1 ? "" : "es"
          } found`
        : balanceCheck.matched_count > 0
          ? "Balance check passed"
          : "Balance check has no comparable readings";
  const checkPanelClass =
    balanceCheck === null
      ? "ocr-balance-check ocr-balance-check-muted"
      : hasMismatches
        ? "ocr-balance-check ocr-balance-check-warning"
        : "ocr-balance-check ocr-balance-check-success";

  const applyBulkBet = () => {
    const parsed = parseAmount(bulkBet);

    if (parsed === null || parsed === undefined) {
      setBulkBetError("Enter a bet of zero or more.");
      setBulkBetMessage(null);
      return;
    }

    const displayValue = toInputValue(parsed);
    setBulkBetError(null);
    setBulkBetMessage(null);
    startBulkSaveTransition(async () => {
      const result = await updateOcrSessionBetAction(
        gameId,
        sessionId,
        parsed,
      );

      if (!result.ok) {
        setBulkBetError(result.error);
        return;
      }

      setBulkBet(displayValue);
      setBulkBetSync((current) => ({
        value: displayValue,
        version: current.version + 1,
      }));
      setBulkBetMessage(
        `Bet updated for ${formatNumber(totalReadings)} ${
          totalReadings === 1 ? "reading" : "readings"
        }.`,
      );
      router.refresh();
    });
  };

  return (
    <>
      <div className={checkPanelClass}>
        <div className="ocr-balance-check-copy">
          <p className="ocr-balance-check-title">{checkTitle}</p>
          {balanceCheck ? (
            <>
              <p className="ocr-balance-check-formula">
                <code>
                  {balanceCheck.formula.includes("=")
                    ? balanceCheck.formula
                    : `balance = ${balanceCheck.formula}`}
                </code>
              </p>
              <p className="ocr-balance-check-note">
                {balanceCheck.unavailable_count > 0
                  ? `${formatNumber(
                      balanceCheck.unavailable_count,
                    )} reading${
                      balanceCheck.unavailable_count === 1 ? " was" : "s were"
                    } missing values needed for the check.`
                  : "Every reading had the values needed for the check."}
              </p>
            </>
          ) : (
            <p className="ocr-balance-check-note">
              Start the API server and reload this session to run the balance
              check.
            </p>
          )}
        </div>
        {balanceCheck ? (
          <div className="ocr-balance-check-stats">
            <span className="badge badge-success">
              {formatNumber(balanceCheck.matched_count)} matched
            </span>
            <span className="badge badge-danger">
              {formatNumber(balanceCheck.mismatched_count)} mismatched
            </span>
            <span className="badge badge-muted">
              {formatNumber(balanceCheck.unavailable_count)} unavailable
            </span>
            <Link
              className="ocr-balance-check-edit"
              href={`/games/${gameId}?edit=balance`}
            >
              Edit formula
            </Link>
          </div>
        ) : null}
      </div>

      {totalReadings > 0 ? (
        <form
          className="ocr-bulk-bet"
          onSubmit={(event) => {
            event.preventDefault();
            applyBulkBet();
          }}
        >
          <div className="ocr-bulk-bet-copy">
            <p className="ocr-bulk-bet-title">Bet is fixed for this session</p>
            <p className="ocr-bulk-bet-note">
              {sharedBet
                ? `Every spin on this page uses ${sharedBet}. Apply a new value to all ${formatNumber(
                    totalReadings,
                  )} active readings at once.`
                : `Apply one value to all ${formatNumber(
                    totalReadings,
                  )} active readings in this session.`}
            </p>
          </div>
          <div className="ocr-bulk-bet-controls">
            <label className="ocr-bulk-bet-field">
              <span>Bet</span>
              <input
                aria-label="Bet for all spins"
                className="input ocr-bulk-bet-input"
                inputMode="decimal"
                min="0"
                onChange={(event) => {
                  setBulkBet(event.target.value);
                  setBulkBetError(null);
                  setBulkBetMessage(null);
                }}
                placeholder={sharedBet ?? "0.00"}
                step="0.01"
                type="number"
                value={bulkBet}
              />
            </label>
            <button
              className="button button-sm button-primary"
              disabled={isBulkSaving}
              type="submit"
            >
              {isBulkSaving
                ? "Applying..."
                : `Apply to all ${formatNumber(totalReadings)}`}
            </button>
          </div>
          {bulkBetError ? (
            <p className="ocr-bulk-bet-error" role="alert">
              {bulkBetError}
            </p>
          ) : null}
          {bulkBetMessage ? (
            <p className="ocr-bulk-bet-message" role="status">
              {bulkBetMessage}
            </p>
          ) : null}
        </form>
      ) : null}

      <div className="table-wrap">
        <table className="data-table ocr-editor-table">
          <thead>
            <tr>
              <th scope="col">Spin</th>
              <th className="numeric" scope="col">
                Balance
              </th>
              <th className="numeric" scope="col">
                Bet
              </th>
              <th className="numeric" scope="col">
                Win
              </th>
              <th className="numeric" scope="col">
                Expected
              </th>
              <th scope="col">Check</th>
              <th scope="col">Free spin</th>
              <th scope="col">Frame</th>
              <th className="table-actions" scope="col">
                Actions
              </th>
            </tr>
          </thead>
          <tbody>
            {readings.length === 0 ? (
              <tr>
                <td className="ocr-editor-empty" colSpan={9}>
                  Every reading in this session has been deleted. Use Undo in
                  the recently deleted list to restore one.
                </td>
              </tr>
            ) : (
              readings.map((reading) => (
                <ReadingRow
                  apiBaseUrl={apiBaseUrl}
                  betSync={bulkBetSync}
                  check={checkByReading.get(reading.id)}
                  gameId={gameId}
                  key={reading.id}
                  onRequestDelete={requestDelete}
                  reading={reading}
                />
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className="ocr-undo-panel">
        <div className="ocr-undo-header">
          <div>
            <p className="ocr-undo-title">Recently deleted</p>
            <p className="ocr-undo-subtitle">
              {deletedReadings.length === 0
                ? "Deleted spins from this session can be restored here."
                : `Undo the most recent deletion (${undoLabel} available).`}
            </p>
          </div>
          <label className="ocr-checkbox">
            <input
              checked={!skipConfirm}
              onChange={(event) =>
                rememberSkipConfirm(!event.target.checked)
              }
              type="checkbox"
            />
            <span>Ask before deleting</span>
          </label>
        </div>

        {deleteError ?? restoreError ? (
          <p className="form-error ocr-undo-error" role="alert">
            {deleteError ?? restoreError}
          </p>
        ) : null}

        {deletedReadings.length > 0 ? (
          <ul className="ocr-undo-list">
            {deletedReadings.map((reading) => (
              <li className="ocr-undo-item" key={reading.id}>
                <span className="ocr-undo-spin">
                  Spin {formatNumber(reading.spin_number)}
                </span>
                <span className="ocr-undo-time">
                  {formatDateTime(reading.deleted_at)}
                </span>
                <button
                  className="ocr-undo-button"
                  disabled={isRestoring}
                  onClick={() => restoreReading(reading)}
                  type="button"
                >
                  {isRestoring && restoringId === reading.id
                    ? "Restoring..."
                    : "Undo"}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      {deleteTarget ? (
        <Modal
          description="The reading is removed from the active table but stays in the recently deleted list."
          onClose={closeDelete}
          title={`Delete ${deleteLabel}?`}
        >
          <div className="modal-form">
            {deleteError ? (
              <p className="form-error" role="alert">
                {deleteError}
              </p>
            ) : null}
            <p className="confirm-copy">
              Delete the reading for <strong>{deleteLabel}</strong> from this
              session?
            </p>
            <label className="ocr-checkbox ocr-undo-option">
              <input
                checked={dontAskAgain}
                onChange={(event) =>
                  setDontAskAgain(event.target.checked)
                }
                type="checkbox"
              />
              <span>Don&apos;t ask again for this browser</span>
            </label>
            <div className="form-actions">
              <button
                className="button button-ghost"
                disabled={isDeleting}
                onClick={closeDelete}
                type="button"
              >
                Cancel
              </button>
              <button
                className="button button-danger"
                disabled={isDeleting}
                onClick={() => deleteReading(deleteTarget, dontAskAgain)}
                type="button"
              >
                {isDeleting ? "Deleting..." : "Delete spin"}
              </button>
            </div>
          </div>
        </Modal>
      ) : null}
    </>
  );
}
