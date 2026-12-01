"use client";

import {
  useEffect,
  useId,
  useRef,
  type MouseEvent,
  type ReactNode,
} from "react";

import { CloseIcon } from "@/components/icons";

export interface ModalProps {
  title: string;
  description?: string;
  size?: "default" | "wide";
  onClose: () => void;
  children: ReactNode;
}

/**
 * Accessible dialog built on the native `<dialog>` element.
 *
 * Renders in the browser's top layer so it is not clipped by page layout, and
 * closes on Escape, backdrop clicks, or the close button. Use the `wide` size
 * for content such as full-size screenshots that needs more horizontal room.
 */
export function Modal({
  title,
  description,
  size = "default",
  onClose,
  children,
}: ModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const descriptionId = useId();
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) {
      return;
    }

    if (!dialog.open) {
      dialog.showModal();
    }

    // Escape normally closes the dialog immediately. Intercept it so the
    // parent controls the close flow and can keep state in sync.
    const handleCancel = (event: Event) => {
      event.preventDefault();
      onCloseRef.current();
    };

    dialog.addEventListener("cancel", handleCancel);
    return () => {
      dialog.removeEventListener("cancel", handleCancel);
      if (dialog.open) {
        dialog.close();
      }
    };
  }, []);

  const handleBackdropClick = (event: MouseEvent<HTMLDialogElement>) => {
    if (event.target === event.currentTarget) {
      onClose();
    }
  };

  return (
    <dialog
      aria-describedby={description ? descriptionId : undefined}
      aria-labelledby={titleId}
      className={size === "wide" ? "modal modal-wide" : "modal"}
      onClick={handleBackdropClick}
      ref={dialogRef}
    >
      <div className="modal-panel">
        <header className="modal-header">
          <div>
            <h2 className="modal-title" id={titleId}>
              {title}
            </h2>
            {description ? (
              <p className="modal-description" id={descriptionId}>
                {description}
              </p>
            ) : null}
          </div>
          <button
            aria-label="Close dialog"
            className="icon-button"
            onClick={onClose}
            type="button"
          >
            <CloseIcon />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
