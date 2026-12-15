import React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { formatDeletionDate } from "../utils/dataDeletion";
import { headingStyle, linkStyle, pageStyle, textStyle } from "./accountPageStyles";

// After a deletion is scheduled (#269): the session has ended, so the
// date comes in the address (`?on=`), or `?now=1` for a deletion at once.
export default function AccountDeletedPage() {
  const [searchParams] = useSearchParams();
  const date = formatDeletionDate(searchParams.get("on"));
  // Deleted at once, with nothing to restore (the delete button under a
  // declined invitation, for an account holding nothing of the person's
  // own; Peter, 2026-12-08). The server finishes it in the background.
  if (searchParams.get("now")) {
    return (
      <div style={pageStyle}>
        <h1 style={headingStyle}>Your account is deleted</h1>
        <p role="status" style={textStyle}>
          You are signed out. Your account and everything in it are being
          deleted now, and this cannot be undone.
        </p>
        <Link to="/" style={linkStyle}>Back to Loore &rarr;</Link>
      </div>
    );
  }
  return (
    <div style={pageStyle}>
      <h1 style={headingStyle}>Your account is deleted</h1>
      <p role="status" style={textStyle}>
        You are signed out.{" "}
        {date
          ? <>If you change your mind, you can still restore it by signing in
            until {date}; after that it is deleted forever, with everything
            in it.</>
          : <>If you change your mind, you can still restore it by signing in
            within 30 days; after that it is deleted forever, with
            everything in it.</>}
      </p>
      <Link to="/" style={linkStyle}>Back to Loore &rarr;</Link>
    </div>
  );
}
