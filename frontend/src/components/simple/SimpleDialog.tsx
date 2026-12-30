// A question over the page. A click beside it does nothing; the answer that changes nothing
// has the focus.

import * as Dialog from "@radix-ui/react-dialog";
import { useRef, type ReactNode, type RefObject } from "react";

interface SimpleDialogProps {
  isOpen: boolean;
  onClose(): void;
  title: string;
  /** Stands right below the title. */
  lead?: string;
  buttons(first: RefObject<HTMLButtonElement | null>): ReactNode;
  children: ReactNode;
  testId?: string;
}

export function SimpleDialog({ isOpen, onClose, title, lead, buttons, children, testId }: SimpleDialogProps) {
  const first = useRef<HTMLButtonElement>(null);
  const opener = useRef<Element | null>(null);
  return (
    <Dialog.Root open={isOpen} onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50" style={{ background: "rgb(36 33 30 / 50%)" }} />
        <Dialog.Content
          className="simple-dialog"
          data-testid={testId}
          aria-describedby={undefined}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            opener.current = document.activeElement;
            first.current?.focus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (opener.current instanceof HTMLElement) opener.current.focus({ preventScroll: true });
          }}
          onPointerDownOutside={(event) => event.preventDefault()}
          onInteractOutside={(event) => event.preventDefault()}
        >
          <div className="in">
            <div>
              <Dialog.Title className="h1">{title}</Dialog.Title>
              {lead !== undefined && (
                <p className="lead" style={{ marginTop: 4 }}>
                  {lead}
                </p>
              )}
            </div>
            {children}
          </div>
          <div className="ft2">{buttons(first)}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
