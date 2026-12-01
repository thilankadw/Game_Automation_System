"use client";

import Link from "next/link";

export interface OcrRunButtonProps {
  gameId: number;
  triggerClassName?: string;
}

/** Opens the dedicated OCR setup and progress screen. */
export function OcrRunButton({
  gameId,
  triggerClassName = "button button-sm",
}: OcrRunButtonProps) {
  return (
    <Link className={triggerClassName} href={`/games/${gameId}/ocr`}>
      Run OCR
    </Link>
  );
}
