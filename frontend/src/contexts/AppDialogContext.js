import { createContext, useContext } from 'react';

// Whether one of App's own dialogs is open: the terms, the updates, the
// both-providers question, the free period's dialog, a new entry, search,
// or a thread opening over the page. A page's dialog that opens by itself
// (Home's empty-account notice) waits while it is, so two dialogs never
// stack. Outside App (a page's own tests) nothing is open.
const AppDialogContext = createContext(false);

export const AppDialogProvider = AppDialogContext.Provider;

export function useAppDialogOpen() {
  return useContext(AppDialogContext);
}
