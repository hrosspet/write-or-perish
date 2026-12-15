import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useInRouterContext, useNavigate } from 'react-router-dom';
import { parseNodeLink, fetchNodeTitle, cachedNodeTitle } from '../utils/nodeLinks';
import { classifyImageSource } from '../utils/markdownImages';
import { normalizeLinkedImages } from '../utils/markdownLinkedImages';
import { checklistRefs } from '../utils/markdown';
import CopyButton from './CopyButton';

/**
 * The app never renders raw HTML (no rehype-raw), so anything the markdown
 * parser classifies as HTML — e.g. a user writing `<user-archive>` around an
 * export template — would otherwise render as flattened plain text with its
 * newlines collapsed. Convert those nodes to code (block or inline, matching
 * where they appear) so the literal text shows with its line breaks intact.
 * Pure HTML comments are dropped: they are authoring metadata, not content.
 */
const INLINE_HTML_PARENTS = new Set([
  'paragraph', 'heading', 'emphasis', 'strong', 'delete', 'link', 'linkReference', 'tableCell',
]);

export function remarkHtmlAsCode() {
  return function transform(node) {
    if (!node.children) return;
    node.children = node.children.flatMap((child) => {
      if (child.type !== 'html') {
        transform(child);
        return [child];
      }
      const value = child.value || '';
      if (/^<!--[\s\S]*-->$/.test(value.trim())) return [];
      return [
        INLINE_HTML_PARENTS.has(node.type)
          ? { type: 'inlineCode', value }
          : { type: 'code', lang: null, value },
      ];
    });
  };
}

/**
 * True when a rendered child is a nested list element (<ul>/<ol>). Detected via
 * the hast `node` react-markdown passes to every component, because when these
 * helpers run the element's `type` is our custom `ul`/`ol` component (a
 * function), not the string 'ul'.
 */
function isListElement(child) {
  const tag = child && child.props && child.props.node && child.props.node.tagName;
  return tag === 'ul' || tag === 'ol';
}

/**
 * Extract plain text from React children recursively, WITHOUT descending into
 * nested lists — so a task item's label is just its own text, not its
 * sub-items' text concatenated (which would never match its source line when
 * toggling).
 */
function extractText(children) {
  let text = '';
  React.Children.forEach(children, child => {
    if (typeof child === 'string') {
      text += child;
    } else if (child && child.props && child.props.children && !isListElement(child)) {
      text += extractText(child.props.children);
    }
  });
  return text;
}

/**
 * Recursively replace checkbox inputs in React children tree.
 * Handles both tight lists (checkbox is direct child of li)
 * and loose lists (checkbox is inside a <p> wrapper).
 * Returns { children, found }.
 */
function replaceCheckboxes(children, renderToggle) {
  let found = false;
  const mapped = React.Children.map(children, child => {
    if (child && child.props && child.props.type === 'checkbox') {
      found = true;
      return renderToggle(!!child.props.checked);
    }
    // Recurse into wrapper elements like <p>, but NOT into nested lists. A
    // nested <li>'s checkbox is still a raw <input> when the parent <li>
    // renders, so descending here would let the parent steal it (binding the
    // toggle to the parent's label). Leaving nested lists untouched lets each
    // nested <li> wire its own checkbox when it renders.
    if (child && child.props && child.props.children && !isListElement(child)) {
      const inner = replaceCheckboxes(child.props.children, renderToggle);
      if (inner.found) {
        found = true;
        return React.cloneElement(child, {}, inner.children);
      }
    }
    return child;
  });
  return { children: mapped, found };
}

const linkStyle = { color: 'var(--accent)', textDecoration: 'underline' };

/**
 * True when a link's visible text is just its own URL — a bare
 * `https://loore.org/node/123` the user pasted (remark-gfm autolinks it) or
 * `[url](url)`. Only those get their text replaced by the node's title; a
 * link the author gave their own words keeps them.
 */
function isBareUrlLink(children, href) {
  const text = extractText(children).trim().replace(/\/$/, '');
  return text === href.replace(/\/$/, '');
}

const unavailableLinkStyle = {
  ...linkStyle,
  color: 'var(--text-muted)',
  fontStyle: 'italic',
};

/**
 * A link to another Loore node, shown as that node's title. While the title
 * loads (one batched request per render pass, cached afterwards) the raw URL
 * stays. A node the viewer cannot see renders as "[Node inaccessible]" and a
 * deleted one as "[Node deleted]" — the same tombstone vocabulary as the
 * thread view — muted but still a link, so the URL survives in the tooltip.
 * Navigates in-app; modifier clicks keep the browser's open-in-new-tab
 * behaviour.
 */
function NodeLink({ nodeId, href, children, onNavigate, ...props }) {
  const [record, setRecord] = React.useState(() => cachedNodeTitle(nodeId));
  React.useEffect(() => {
    let alive = true;
    if (record === undefined) {
      fetchNodeTitle(nodeId).then((r) => { if (alive) setRecord(r); });
    }
    return () => { alive = false; };
  }, [nodeId, record]);
  let label = children;
  let style = linkStyle;
  if (record === null) {
    label = '[Node inaccessible]';
    style = unavailableLinkStyle;
  } else if (record && record.deleted) {
    label = '[Node deleted]';
    style = unavailableLinkStyle;
  } else if (record && record.title) {
    label = record.title;
  }
  return (
    <a
      href={`/node/${nodeId}`}
      className="loore-node-link"
      title={label !== children ? href : undefined}
      style={style}
      onClick={(e) => {
        e.stopPropagation();
        if (e.defaultPrevented || e.button !== 0
            || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        onNavigate(`/node/${nodeId}`);
      }}
      {...props}
    >{label}</a>
  );
}

function RoutedNodeLink(props) {
  const navigate = useNavigate();
  return <NodeLink onNavigate={navigate} {...props} />;
}

/**
 * Inline "add a task here" input row, shown below a checklist item when its
 * hover "+" is clicked. Type + Enter inserts; Esc / blur-when-empty cancels.
 */
function AddTaskInput({ onSubmit, onCancel }) {
  const [val, setVal] = React.useState('');
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', margin: '4px 0' }}>
      <span style={{ width: '18px', height: '18px', borderRadius: '50%', border: '1.5px dashed var(--border-hover)', flexShrink: 0, opacity: 0.5 }} />
      <input
        autoFocus
        value={val}
        onChange={(e) => setVal(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); const t = val.trim(); if (t) onSubmit(t); }
          else if (e.key === 'Escape') { e.preventDefault(); onCancel(); }
        }}
        onBlur={() => { if (!val.trim()) onCancel(); }}
        placeholder="New item…"
        style={{ flex: 1, minWidth: 0, background: 'var(--bg-card)', border: '1px solid var(--border)', borderRadius: '6px', color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontSize: '0.92em', padding: '4px 8px' }}
      />
    </div>
  );
}

// The per-render values the `li` and `a` renderers need. They travel through
// context rather than closures so the `components` map handed to
// ReactMarkdown can keep the same function identities across renders (#321):
// a new identity is a new component type, and React then unmounts and
// remounts every list item and link on every render. A remount took the
// checkbox the user had just clicked (and so focused) out of the DOM
// mid-commit, the browser laid out the half-removed page while moving focus,
// and the page jumped to the top. It also wiped a half-typed "+" item on any
// unrelated parent re-render.
const MarkdownContext = React.createContext({});

const toggleBaseStyle = {
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  width: '18px',
  height: '18px',
  borderRadius: '50%',
  flexShrink: 0,
  marginRight: '8px',
  fontSize: '0.6rem',
  color: 'var(--bg-deep)',
  fontWeight: 600,
  transition: 'all 0.3s',
  verticalAlign: 'middle',
};

function MarkdownListItem({ node, children: liChildren, ...props }) {
  const {
    onCheckboxToggle, onAddTask, addingAfter, setAddingAfter, checklistRefs: refs,
  } = React.useContext(MarkdownContext);
  const isTask = props.className === 'task-list-item';

  if (!isTask) {
    return (
      <li
        style={{
          whiteSpace: 'normal',
          overflowWrap: 'break-word',
          marginBottom: '2px',
        }}
        {...props}
      >
        {liChildren}
      </li>
    );
  }

  const itemText = (onCheckboxToggle || onAddTask) ? extractText(liChildren).trim() : null;
  // Which line of the text this item is: its checklist key, which line with
  // that key it is and how many there are (checklistRefs), so a tick changes
  // only this line when other lines have the same text. react-markdown
  // always gives a position; without one the item is named by its text alone
  // (every line with that text, the rule before 2026-12-08). An item whose
  // line is not a `- [ ]` line of the text (`* [ ]`, `1. [ ]`, inside a
  // quote block) is not tickable: no edit could find that line, and naming
  // it by its text would tick another line with the same text.
  const start = node && node.position && node.position.start;
  const offset = start && typeof start.offset === 'number' ? start.offset : null;
  const ref = offset !== null && refs ? refs.get(offset) : undefined;
  const toggle = !onCheckboxToggle ? null
    : ref ? (isChecked) => onCheckboxToggle(ref.key, isChecked, ref.occurrence, ref.count)
      : offset === null ? (isChecked) => onCheckboxToggle(itemText, isChecked)
        : null;
  // The row "+" names its row the same way; on a row that is not a `- [ ]`
  // line it keeps the text rule (insertItemAfter also finds `* ` rows).
  const addAfter = (t) => (ref
    ? onAddTask(ref.key, t, ref.occurrence, ref.count)
    : onAddTask(itemText, t));
  const rowId = ref ? `${ref.occurrence}:${ref.key}` : offset !== null ? `@${offset}` : `:${itemText}`;
  const { children: filteredChildren } = replaceCheckboxes(
    liChildren,
    (isChecked) => {
      const interactive = !!toggle;
      const handlers = interactive ? {
        onClick: (e) => {
          e.preventDefault();
          toggle(isChecked);
        },
        role: 'checkbox',
        'aria-checked': isChecked,
        tabIndex: 0,
        onKeyDown: (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            toggle(isChecked);
          }
        },
      } : {};
      return (
        <span
          {...handlers}
          style={{
            ...toggleBaseStyle,
            border: `1.5px solid ${isChecked ? 'var(--accent-dim)' : 'var(--border-hover)'}`,
            background: isChecked ? 'var(--accent-dim)' : 'none',
            cursor: interactive ? 'pointer' : 'inherit',
          }}
        >
          {isChecked && '✓'}
        </span>
      );
    },
  );

  const childArr = React.Children.toArray(filteredChildren);
  const ownContent = childArr.filter((c) => !isListElement(c));
  const nestedLists = childArr.filter((c) => isListElement(c));
  const addable = !!onAddTask;

  return (
    <li
      style={{
        whiteSpace: 'normal',
        overflowWrap: 'break-word',
        marginBottom: '2px',
        listStyleType: 'none',
      }}
      {...props}
    >
      <span className="loore-task-row" style={{ display: 'block' }}>
        {ownContent}
        {addable && (
          <button
            type="button"
            className="loore-add-task"
            title="Add an item below"
            aria-label="Add an item below"
            onMouseDown={(e) => { e.preventDefault(); e.stopPropagation(); setAddingAfter(rowId); }}
            onClick={(e) => { e.preventDefault(); e.stopPropagation(); setAddingAfter(rowId); }}
            style={{
              background: 'none',
              border: 'none',
              color: 'var(--accent)',
              cursor: 'pointer',
              fontSize: '1.1em',
              lineHeight: 1,
              padding: '0 2px',
              marginLeft: '4px',
              verticalAlign: 'middle',
            }}
          >+</button>
        )}
      </span>
      {nestedLists}
      {addable && addingAfter === rowId && (
        <AddTaskInput
          onSubmit={(t) => { addAfter(t); setAddingAfter(null); }}
          onCancel={() => setAddingAfter(null)}
        />
      )}
    </li>
  );
}

// True inside a link's text. An image placeholder there must not be a second
// link (an <a> cannot contain an <a>), so it is plain text and a click
// follows the outer link.
const InsideLinkContext = React.createContext(false);

const imagePlaceholderStyle = {
  display: 'inline-block',
  maxWidth: '100%',
  padding: '1px 8px',
  border: '1px solid var(--border)',
  borderRadius: '6px',
  color: 'var(--text-muted)',
  fontSize: '0.9em',
  fontStyle: 'normal',
  textDecoration: 'none',
  overflowWrap: 'anywhere',
};

/**
 * A markdown image (#441). Loore's own media loads as before. Any other image
 * shows as "Image from <host>: <alt>" and opens in a new tab only when
 * clicked, so showing a node never contacts an outside server by itself.
 */
function MarkdownImage({ node, src, alt, ...props }) {
  const insideLink = React.useContext(InsideLinkContext);
  const source = classifyImageSource(src);
  if (source.kind === 'own') {
    return <img alt={alt || ''} style={{ maxWidth: '100%', height: 'auto' }} {...props} src={src} />;
  }
  if (source.kind === 'none') {
    return alt ? <span style={{ color: 'var(--text-muted)' }}>{alt}</span> : null;
  }
  const label = alt ? `Image from ${source.host}: ${alt}` : `Image from ${source.host}`;
  if (insideLink) {
    return <span className="loore-image-placeholder" style={imagePlaceholderStyle}>{label}</span>;
  }
  return (
    <a
      href={source.url}
      className="loore-image-placeholder"
      style={imagePlaceholderStyle}
      target="_blank"
      rel="noopener noreferrer"
      title="Opens the image in a new tab"
      onClick={(e) => e.stopPropagation()}
    >{label}</a>
  );
}

function MarkdownLink({ node, children, href, ...props }) {
  const { onInternalLinkClick, inRouter, guestLinks } = React.useContext(MarkdownContext);
  const nodeId = href ? parseNodeLink(href) : null;
  if (nodeId !== null && isBareUrlLink(children, href)) {
    // Keyed on the target: the link component now survives re-renders, so an
    // edit that points this position at another node must reset its title.
    if (onInternalLinkClick) {
      return <NodeLink key={nodeId} nodeId={nodeId} href={href} onNavigate={onInternalLinkClick} {...props}>{children}</NodeLink>;
    }
    if (inRouter) {
      return <RoutedNodeLink key={nodeId} nodeId={nodeId} href={href} {...props}>{children}</RoutedNodeLink>;
    }
    return <NodeLink key={nodeId} nodeId={nodeId} href={href} onNavigate={(to) => { window.location.assign(to); }} {...props}>{children}</NodeLink>;
  }
  if (onInternalLinkClick && href && href.startsWith('/')) {
    return (
      <a
        href={href}
        style={{ color: 'var(--accent)', textDecoration: 'underline' }}
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          onInternalLinkClick(href);
        }}
        {...props}
      ><InsideLinkContext.Provider value>{children}</InsideLinkContext.Provider></a>
    );
  }
  return (
    <a
      href={href}
      style={{ color: 'var(--accent)', textDecoration: 'underline' }}
      target="_blank"
      rel={guestLinks ? 'noopener noreferrer nofollow ugc' : 'noopener noreferrer'}
      onClick={(e) => e.stopPropagation()}
      {...props}
    ><InsideLinkContext.Provider value>{children}</InsideLinkContext.Provider></a>
  );
}

/** Plain text of a React node tree (code children can be nested elements). */
function nodeText(node) {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join('');
  return nodeText(node.props && node.props.children);
}

/**
 * Fenced code block with a copy button at its top right. The button sits on a
 * wrapper outside the scrolling <pre>, so it stays visible on long or
 * horizontally scrolling blocks; it has a card-colored backdrop so it never
 * leaves text half hidden beneath it. Copies the text as shown (the parser's
 * single trailing newline is dropped). Inline code never goes through here.
 */
export const CodeBlock = ({ node, children, ...props }) => {
  const text = nodeText(children).replace(/\n$/, '');
  return (
    <div style={{ position: 'relative', margin: '0.75em 0' }}>
      <pre
        style={{
          background: 'var(--bg-card)',
          border: '1px solid var(--border)',
          borderRadius: '6px',
          padding: '0.75em 1em',
          margin: 0,
          overflowX: 'auto',
          fontSize: '0.9em',
        }}
        {...props}
      >
        {children}
      </pre>
      <CopyButton
        text={text}
        title="Copy code"
        style={{
          position: 'absolute', top: '6px', right: '6px',
          background: 'var(--bg-card)', borderRadius: '4px',
        }}
      />
    </div>
  );
};

const REMARK_PLUGINS = [remarkGfm, remarkHtmlAsCode];

/**
 * MarkdownBody — shared ReactMarkdown wrapper with consistent styling.
 *
 * Props:
 *   children: markdown string
 *   style: optional style object applied to the outer <div>
 *   paragraphMargin: optional margin for <p> elements (default: "0.5em 0")
 *   onCheckboxToggle: optional callback(key, currentChecked, occurrence, count)
 *     for clickable checkboxes: the clicked line is the `occurrence`-th of the
 *     `count` checklist lines whose label (inline markdown stripped) is
 *     `key`; pass them on to tickEdit / toggleCheckbox (utils/markdown.js)
 *   onAddTask: optional callback(afterKey, newText, occurrence, count) —
 *     enables the per-row hover "+"; the row is named as for onCheckboxToggle
 *   checklistText, checklistOffset: when `children` is a piece of a longer
 *     text that ticks edit (QuotedContent's pieces between quotes), that
 *     text and where the piece starts in it, so occurrences count its lines
 *     above the piece too
 *   onInternalLinkClick: optional callback(href) for app-internal links
 *     (href starting with "/"). When set, those links suppress the default
 *     new-tab behavior and hand navigation to the caller — e.g. the updates
 *     modal closes itself and navigates in-tab, since a new tab would just
 *     show the same unread modal again. External links keep opening in a
 *     new tab regardless.
 *   guestLinks: the text is a reply under another person's public piece;
 *     its outside links tell search engines not to follow them, as the
 *     server-rendered public page does (backend/utils/public_html.py).
 */
// flowText: render paragraphs with standard markdown soft-wrap semantics
// (single source newlines flow into the line) instead of the default
// pre-wrap. The default preserves newlines because node content (user
// writing, LLM replies) depends on it; AUTHORED markdown wrapped at a
// fixed column (e.g. the user changelog) must opt in to flow, or every
// source line break renders literally — unreadable on narrow screens.
// inline: render a single line of markdown as phrasing content (a <span>
// wrapper, paragraphs as <span>s) so it can sit inside an existing label —
// e.g. a Todo item's text — instead of forcing block layout.
// rehypePlugins: extra rehype plugins (the first letters' letter page
// wraps its words to write them out one by one, and turns its notes into
// spans).
const MarkdownBody = ({ children, style, paragraphMargin = '0.5em 0', flowText = false, inline = false, onCheckboxToggle, onAddTask, onInternalLinkClick, guestLinks = false, rehypePlugins, checklistText, checklistOffset = 0 }) => {
  const [addingAfter, setAddingAfter] = React.useState(null);
  // MarkdownBody renders inside the app's BrowserRouter, but unit tests and
  // any future router-less host must not crash on useNavigate.
  const inRouter = useInRouterContext();
  // Clips saved before extension 0.1.2 hold broken linked images.
  const source = React.useMemo(() => normalizeLinkedImages(children), [children]);
  // Which checklist line each rendered task item is, by where it starts in
  // `source` (react-markdown's positions refer to the string it parsed).
  const interactive = !!(onCheckboxToggle || onAddTask);
  const refs = React.useMemo(
    () => (interactive
      ? checklistRefs(source, children, checklistText === undefined ? children : checklistText, checklistOffset)
      : null),
    [interactive, source, children, checklistText, checklistOffset],
  );
  const context = React.useMemo(
    () => ({
      onCheckboxToggle, onAddTask, onInternalLinkClick, inRouter, addingAfter, setAddingAfter, guestLinks,
      checklistRefs: refs,
    }),
    [onCheckboxToggle, onAddTask, onInternalLinkClick, inRouter, addingAfter, guestLinks, refs],
  );
  // Memoized on the layout props only: everything that changes from render
  // to render reaches `li` and `a` through MarkdownContext (see above).
  const components = React.useMemo(() => ({
    h1: ({ node, children, ...props }) => (
      <h1 style={{ fontFamily: 'var(--serif)', fontSize: '2.2em', fontWeight: 700, lineHeight: 1.2, margin: '1.2em 0 0.4em', color: 'var(--text-primary)' }} {...props}>{children}</h1>
    ),
    h2: ({ node, children, ...props }) => (
      <h2 style={{ fontFamily: 'var(--serif)', fontSize: '1.8em', fontWeight: 700, lineHeight: 1.25, margin: '1.1em 0 0.4em', color: 'var(--text-primary)' }} {...props}>{children}</h2>
    ),
    h3: ({ node, children, ...props }) => (
      <h3 style={{ fontFamily: 'var(--serif)', fontSize: '1.5em', fontWeight: 600, lineHeight: 1.3, margin: '1em 0 0.35em', color: 'var(--text-primary)' }} {...props}>{children}</h3>
    ),
    h4: ({ node, children, ...props }) => (
      <h4 style={{ fontFamily: 'var(--serif)', fontSize: '1.25em', fontWeight: 600, lineHeight: 1.3, margin: '1em 0 0.35em', color: 'var(--text-primary)' }} {...props}>{children}</h4>
    ),
    h5: ({ node, children, ...props }) => (
      <h5 style={{ fontFamily: 'var(--serif)', fontSize: '1.1em', fontWeight: 600, lineHeight: 1.35, margin: '0.9em 0 0.3em', color: 'var(--text-primary)' }} {...props}>{children}</h5>
    ),
    h6: ({ node, children, ...props }) => (
      <h6 style={{ fontFamily: 'var(--serif)', fontSize: '0.95em', fontWeight: 600, lineHeight: 1.35, margin: '0.9em 0 0.3em', color: 'var(--text-primary)' }} {...props}>{children}</h6>
    ),
    p: ({ node, ...props }) => (
      inline
        ? <span {...props} />
        : <p style={{ whiteSpace: flowText ? 'normal' : 'pre-wrap', overflowWrap: 'break-word', margin: paragraphMargin }} {...props} />
    ),
    blockquote: ({ node, ...props }) => (
      <blockquote
        style={{
          borderLeft: '3px solid var(--accent-dim)',
          background: 'var(--bg-card)',
          padding: '0.5em 1em',
          margin: '0.75em 0',
          color: 'var(--text-secondary)',
          fontStyle: 'italic',
        }}
        {...props}
      />
    ),
    strong: ({ node, ...props }) => (
      <strong style={{ fontWeight: 700 }} {...props} />
    ),
    em: ({ node, ...props }) => (
      <em style={{ fontStyle: 'italic' }} {...props} />
    ),
    del: ({ node, ...props }) => (
      <del style={{ textDecoration: 'line-through', color: 'var(--text-muted)' }} {...props} />
    ),
    img: MarkdownImage,
    ul: ({ node, ...props }) => {
      const isTaskList = (props.className || '').split(/\s+/).includes('contains-task-list');
      // Task lists are styled via the `.loore-md ul.contains-task-list` rules in
      // index.css so nested levels indent correctly. Inline padding here would
      // override that CSS and flatten the tree (#138). Plain lists stay inline.
      return isTaskList
        ? <ul {...props} />
        : <ul style={{ margin: '4px 0', paddingLeft: '24px' }} {...props} />;
    },
    ol: ({ node, ...props }) => (
      <ol style={{ margin: '4px 0', paddingLeft: '24px' }} {...props} />
    ),
    li: MarkdownListItem,
    hr: ({ node, ...props }) => (
      <hr style={{ border: 'none', borderTop: '1px solid var(--border)', margin: '20px 0' }} {...props} />
    ),
    pre: CodeBlock,
    code: ({ node, inline, className, children, ...props }) =>
      inline ? (
        <code style={{ whiteSpace: 'pre-wrap', overflowWrap: 'break-word', fontSize: '0.9em' }} {...props}>
          {children}
        </code>
      ) : (
        <code className={className} {...props}>{children}</code>
      ),
    a: MarkdownLink,
    table: ({ node, ...props }) => (
      <div style={{ overflowX: 'auto', margin: '8px 0' }}>
        <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: '0.9em' }} {...props} />
      </div>
    ),
    thead: ({ node, ...props }) => (
      <thead style={{ borderBottom: '2px solid var(--border)' }} {...props} />
    ),
    th: ({ node, ...props }) => (
      <th style={{ padding: '6px 10px', textAlign: 'left', fontWeight: 600, whiteSpace: 'nowrap' }} {...props} />
    ),
    td: ({ node, ...props }) => (
      <td style={{ padding: '6px 10px', borderTop: '1px solid var(--border)' }} {...props} />
    ),
  }), [inline, flowText, paragraphMargin]);

  const Wrapper = inline ? 'span' : 'div';
  return (
    <MarkdownContext.Provider value={context}>
      <Wrapper className="loore-md" style={style}>
        <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={rehypePlugins} components={components}>
          {source}
        </ReactMarkdown>
      </Wrapper>
    </MarkdownContext.Provider>
  );
};

export default MarkdownBody;
