import React from "react";
import Fade from "../utils/Fade";
import useBetaWording from "../hooks/useBetaWording";

// Three texts change once the Beta is open (BETA_WORDING): Glean's three
// sources, saved references used in conversations by default, and the
// addresses to write to (nobody is named before the Beta). Until then
// they say what is true today.
export const APPS_TEXT = "The iPhone app, the Android app and a Chrome extension that saves the page you are reading are being tested right now. To try one, ";
export const APPS_ASK_BETA = "write to info@loore.org or to @hrosspet on X.";
export const APPS_ASK_TODAY = "tell Loore in Voice or Text mode that you want to test it, and it passes your request on.";
export const GLEAN_TODAY = "When you ask, Glean reads the latest day of posts in the Community Archive, a public archive of tweets, against your profile and intentions, and shows you the few worth your time. Some days that is none. Glean is on for accounts with X or Community Archive data.";
export const GLEAN_BETA = "When you ask, Glean reads the latest day of three sources against your profile and intentions: posts in the Community Archive, a public archive of tweets; the day's news; and the Sentinel monitor's digest of world risks. It shows you the few items worth your time. Some days that is none.";
export const REFERENCES_TODAY = "Save a link, a PDF or your X bookmarks as a reference, and keep what you read next to what you write. Switch on External references in your Account and Loore draws on them in your conversations.";
export const REFERENCES_BETA = "Save a link, a PDF or your X bookmarks as a reference, and keep what you read next to what you write. Loore draws on them in your conversations; you can switch that off in your Account.";

function HowToTip({ icon, title, body }) {
  return (
    <div style={{
      background: "var(--bg-card)", border: "1px solid var(--border)",
      borderRadius: 10, padding: "1.4rem 1.5rem",
    }}>
      <div style={{
        display: "flex", alignItems: "center", gap: "0.7rem",
        marginBottom: "0.7rem",
      }}>
        <span style={{ fontSize: "1rem", color: "var(--accent)", opacity: 0.7 }}>{icon}</span>
        <span style={{
          fontFamily: "var(--sans)", fontWeight: 400, fontSize: "0.88rem",
          color: "var(--text-primary)",
        }}>{title}</span>
      </div>
      <p style={{
        fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.88rem",
        lineHeight: 1.7, color: "var(--text-muted)",
      }}>{body}</p>
    </div>
  );
}

function WorkflowCard({ title, description, steps }) {
  return (
    <div style={{
      background: "var(--bg-card)", border: "1px solid var(--border)",
      borderRadius: 12, padding: "1.8rem 2rem", marginBottom: "1rem",
    }}>
      <h3 style={{
        fontFamily: "var(--serif)", fontWeight: 400, fontSize: "1.15rem",
        color: "var(--text-primary)", marginBottom: "0.6rem",
      }}>{title}</h3>
      <p style={{
        fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.9rem",
        lineHeight: 1.75, color: "var(--text-secondary)", marginBottom: "1.2rem",
      }}>{description}</p>
      <div style={{
        display: "flex", flexWrap: "wrap", gap: "0.5rem",
      }}>
        {steps.map((step, i) => (
          <React.Fragment key={i}>
            <span style={{
              fontFamily: "var(--sans)", fontSize: "0.72rem", fontWeight: 400,
              letterSpacing: "0.05em",
              color: "var(--accent)", opacity: 0.7,
              background: "var(--accent-subtle)",
              padding: "4px 10px", borderRadius: 4,
            }}>{step}</span>
            {i < steps.length - 1 && (
              <span style={{
                color: "var(--text-muted)", opacity: 0.4,
                fontSize: "0.75rem", lineHeight: "24px",
              }}>&rarr;</span>
            )}
          </React.Fragment>
        ))}
      </div>
    </div>
  );
}

export default function HowToPage() {
  const beta = useBetaWording();
  return (
    <div style={{ padding: "0 2rem" }}>
      {/* Header */}
      <div style={{
        display: "flex", flexDirection: "column", alignItems: "center",
        textAlign: "center", padding: "5rem 0 3rem",
      }}>
        <Fade>
          <div style={{
            fontFamily: "var(--sans)", fontSize: "0.72rem", letterSpacing: "0.2em",
            textTransform: "uppercase", color: "var(--text-muted)", marginBottom: "2rem",
          }}>How to use Loore</div>
        </Fade>
        <Fade delay={0.1}>
          <h1 style={{
            fontFamily: "var(--serif)", fontWeight: 300,
            fontSize: "clamp(1.8rem, 4.5vw, 3rem)", lineHeight: 1.2,
            color: "var(--text-primary)", maxWidth: 600, marginBottom: "1.2rem",
          }}>
            Practical tips &amp; <em style={{ fontStyle: "italic", color: "var(--accent)" }}>workflows</em>
          </h1>
        </Fade>
        <Fade delay={0.18}>
          <p style={{
            fontFamily: "var(--sans)", fontWeight: 300, fontSize: "1rem",
            lineHeight: 1.8, color: "var(--text-secondary)", maxWidth: 480,
          }}>
            Loore is flexible enough to fit how you think. Here's what the
            basics look like — and some workflows that are being used on Loore every day.
          </p>
        </Fade>
      </div>

      {/* The Basics */}
      <div style={{ maxWidth: 580, margin: "0 auto", padding: "0 0 4rem" }}>
        <Fade>
          <div style={{
            fontFamily: "var(--sans)", fontSize: "0.7rem", letterSpacing: "0.18em",
            textTransform: "uppercase", color: "var(--accent)", opacity: 0.7,
            marginBottom: "1.5rem", paddingBottom: "0.8rem",
            borderBottom: "1px solid var(--border)",
          }}>The Basics</div>
        </Fade>
        <div style={{ display: "flex", flexDirection: "column", gap: "0.8rem" }}>
          <Fade delay={0.04}>
            <HowToTip
              icon={"\u25C7"}
              title="Conversations branch"
              body="Every message can become a fork. Follow one thread of thought, then go back and explore another. Your thinking doesn't have to be linear."
            />
          </Fade>
          <Fade delay={0.08}>
            <HowToTip
              icon={"\u25C8"}
              title="Talk it through in Voice mode"
              body="Speak, and Loore answers aloud. Every turn is transcribed, so a conversation you had out loud is there afterwards to read, search and edit."
            />
          </Fade>
          <Fade delay={0.12}>
            <HowToTip
              icon={"\u2726"}
              title="Your profile grows with you"
              body="Loore builds a living understanding of who you are — your values, patterns, intentions. The more you share, the more personal and useful its reflections become. You can read the profile and correct it."
            />
          </Fade>
          <Fade delay={0.16}>
            <HowToTip
              icon={"\u2B21"}
              title="Multiple AI models, one conversation"
              body="Use different language models within the same thread. Compare perspectives. Choose the voice that resonates. Branch a response to try a different model."
            />
          </Fade>
          <Fade delay={0.2}>
            <HowToTip
              icon={"\u25C6"}
              title="Import what you've already written"
              body="Bring in your notes and journals (Markdown or Obsidian, Word, PDF), your X archive, and your earlier conversations with ChatGPT or Claude. A folder of notes can become one long thread or one entry per file. Everything you bring in stays private, and you choose how AI may use the batch."
            />
          </Fade>
          <Fade delay={0.24}>
            <HowToTip
              icon={"\u25A3"}
              title="Link and quote across threads"
              body="Quote from one thread into another. Split off tangents into their own conversations without losing the original. In Voice and Text mode, Loore can also search your past entries by itself when the conversation calls for it."
            />
          </Fade>
          <Fade delay={0.28}>
            <HowToTip
              icon={"\u2B21"}
              title="Intentions and to-dos"
              body="Loore keeps a list of your intentions and a to-do list, both yours to read and edit. An intention it only suspects is noted as a guess and becomes yours when you say so. Changes to your to-dos wait for your confirmation."
            />
          </Fade>
          <Fade delay={0.32}>
            <HowToTip
              icon={"\u25C6"}
              title="Glean: a few things worth your attention"
              body={beta ? GLEAN_BETA : GLEAN_TODAY}
            />
          </Fade>
          <Fade delay={0.36}>
            <HowToTip
              icon={"\u25A3"}
              title="References: what others wrote"
              body={beta ? REFERENCES_BETA : REFERENCES_TODAY}
            />
          </Fade>
          <Fade delay={0.4}>
            <HowToTip
              icon={"\u25C7"}
              title="On your phone and in your browser"
              body={APPS_TEXT + (beta ? APPS_ASK_BETA : APPS_ASK_TODAY)}
            />
          </Fade>
        </div>
      </div>

      {/* Workflows */}
      <div style={{ maxWidth: 580, margin: "0 auto", padding: "0 0 4rem" }}>
        <Fade>
          <div style={{
            fontFamily: "var(--sans)", fontSize: "0.7rem", letterSpacing: "0.18em",
            textTransform: "uppercase", color: "var(--accent)", opacity: 0.7,
            marginBottom: "0.8rem", paddingBottom: "0.8rem",
            borderBottom: "1px solid var(--border)",
          }}>Workflows</div>
        </Fade>
        <Fade>
          <p style={{
            fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem",
            lineHeight: 1.75, color: "var(--text-muted)", marginBottom: "1.5rem",
          }}>
            These are real workflows being used daily in Loore right now.
            They emerge naturally from combining the building blocks above.
          </p>
        </Fade>

        <Fade delay={0.06}>
          <WorkflowCard
            title="Daily prioritization"
            description="Each morning, tell Loore how you slept, what's on your mind and what the day looks like. It already knows your profile and your intentions and can open your to-do list, so it can say what to do first today. It suggests an order for the day and updates your to-do list when you agree."
            steps={["State update", "Your to-do list", "AI prioritization", "You confirm"]}
          />
        </Fade>
        <Fade delay={0.1}>
          <WorkflowCard
            title="Walk-and-reflect"
            description="Open Voice mode on a walk and say whatever's on your mind. Loore answers aloud, with your profile in mind: what patterns is it seeing? What was vague that now has a name? The transcript is in your Log afterwards. The walk becomes a reflection session."
            steps={["Voice mode", "Spoken reply", "Transcript in your Log"]}
          />
        </Fade>
        <Fade delay={0.14}>
          <WorkflowCard
            title="Chat with your archive"
            description="In Voice or Text mode, ask about your own past and Loore searches your entries for what is relevant. Ask Loore to assess your personal type (e.g. Enneagram, MBTI, or any typology of your choosing) with reasoning, find recurring themes across months of entries, or surface connections between experiences you hadn't noticed."
            steps={["Your archive", "A question", "Deep analysis"]}
          />
        </Fade>
        <Fade delay={0.18}>
          <WorkflowCard
            title="Import and discover"
            description="Import a folder of journal entries, your X archive, or your earlier conversations with ChatGPT or Claude. Let Loore build a user profile from them. Suddenly months or years of scattered writing become a coherent picture — patterns, values, and blind spots you didn't know you had."
            steps={["Import files", "Profile generation", "Self-discovery"]}
          />
        </Fade>
        <Fade delay={0.22}>
          <WorkflowCard
            title="Feedback loop"
            description="When Loore's advice misses the mark, tell it why. Your correction gets absorbed — next time, it factors in what it learned. The more you push back, the sharper the reflection becomes. It's not about being right; it's about learning you."
            steps={["AI suggestion", "Your correction", "Adjusted future advice"]}
          />
        </Fade>
      </div>

      {/* Closing */}
      <div style={{
        maxWidth: 480, margin: "0 auto", padding: "2rem 0 5rem",
        textAlign: "center",
      }}>
        <Fade>
          <div style={{ width: 40, height: 1, background: "var(--accent)", opacity: 0.3, margin: "0 auto 2.5rem" }} />
        </Fade>
        <Fade delay={0.08}>
          <p style={{
            fontFamily: "var(--serif)", fontWeight: 300,
            fontSize: "clamp(1.2rem, 2.5vw, 1.5rem)",
            lineHeight: 1.5, color: "var(--text-secondary)", marginBottom: "1rem",
          }}>
            These workflows emerged naturally.
          </p>
        </Fade>
        <Fade delay={0.14}>
          <p style={{
            fontFamily: "var(--sans)", fontWeight: 300, fontSize: "0.92rem",
            lineHeight: 1.8, color: "var(--text-muted)", maxWidth: 400, margin: "0 auto",
          }}>
            Yours will too. Start with what feels natural and let the
            tools surprise you. If you discover a workflow that works,
            we'd love to hear about it.
          </p>
        </Fade>
      </div>
    </div>
  );
}
