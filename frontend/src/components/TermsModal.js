import React, { useState } from 'react';
import api from '../api';
import TermsText from './TermsText';

function TermsModal({ onAccepted }) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleAgree = () => {
    setLoading(true);
    api.post('/terms/accept')
      .then(response => {
        setLoading(false);
        onAccepted();
      })
      .catch(err => {
        setLoading(false);
        setError("Error accepting terms. Please try again.");
      });
  };

  const modalStyle = {
    position: "fixed",
    top: 0, left: 0, right: 0, bottom: 0,
    backgroundColor: "rgba(0, 0, 0, 0.7)",
    backdropFilter: "blur(8px)",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    zIndex: 10000
  };

  const contentStyle = {
    background: "var(--bg-card)",
    border: "1px solid var(--border)",
    padding: "2rem",
    borderRadius: "12px",
    width: "80%",
    maxWidth: "800px",
    color: "var(--text-primary)",
    maxHeight: "80vh",
    overflowY: "auto",
    fontFamily: "var(--sans)",
    fontWeight: 300,
  };

  return (
    <div style={modalStyle}>
      <div style={contentStyle}>
        <h2 style={{ fontFamily: "var(--serif)", fontWeight: 300, fontSize: "1.6rem" }}>
          Terms &amp; Conditions
        </h2>
        <p style={{ fontSize: "0.85rem", margin: "0 0 1rem" }}>
          <a href="/terms" target="_blank" rel="noopener noreferrer"
            style={{ color: "var(--accent)" }}>Open as a page</a>
        </p>

        <TermsText />

        {error && <p style={{ color: "var(--accent)" }}>{error}</p>}
        <button
          onClick={handleAgree}
          disabled={loading}
          style={{
            marginTop: "20px",
            borderColor: "var(--accent)",
            color: "var(--accent)",
            padding: "12px 24px",
            fontSize: "1rem",
          }}
        >
          {loading ? "Processing..." : "I Agree"}
        </button>
      </div>
    </div>
  );
}

export default TermsModal;
