"""Tests for quote resolution utilities."""

import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

# A stand-in for celery's logger only where celery is not loaded (as in
# the other test files): a loaded module is never replaced.
sys.modules.setdefault('celery', MagicMock())
sys.modules.setdefault('celery.utils', MagicMock())
sys.modules.setdefault('celery.utils.log', MagicMock())

# Mock backend.models so the import of quotes.py doesn't pull in
# SQLAlchemy models, but keep it as a module-level variable only —
# do NOT insert it into sys.modules (that breaks other test files).
mock_models = MagicMock()

from backend.utils.quotes import (  # noqa: E402
    find_quote_ids,
    has_quotes,
    resolve_quotes,
    ExportQuoteResolver,
    resolve_quotes_for_export,
)


class TestFindQuoteIds:
    """Test quote ID extraction from content."""

    def test_no_quotes(self):
        """Test content with no quotes returns empty list."""
        assert find_quote_ids("Hello world") == []
        assert find_quote_ids("") == []
        assert find_quote_ids(None) == []

    def test_single_quote(self):
        """Test extracting a single quote ID."""
        assert find_quote_ids("Check this: {quote:123}") == [123]

    def test_multiple_quotes(self):
        """Test extracting multiple quote IDs."""
        content = "See {quote:1} and {quote:2} and {quote:3}"
        assert find_quote_ids(content) == [1, 2, 3]

    def test_duplicate_quotes(self):
        """Test that duplicate quote IDs are all returned."""
        content = "{quote:5} repeated {quote:5}"
        assert find_quote_ids(content) == [5, 5]

    def test_quote_in_text(self):
        """Test quote embedded in regular text."""
        content = "As I mentioned in {quote:42}, this is important."
        assert find_quote_ids(content) == [42]


class TestHasQuotes:
    """Test quote detection."""

    def test_has_quotes_true(self):
        """Test detecting quotes in content."""
        assert has_quotes("{quote:1}") is True
        assert has_quotes("text {quote:99} more text") is True

    def test_has_quotes_false(self):
        """Test content without quotes."""
        assert has_quotes("no quotes here") is False
        assert has_quotes("") is False
        assert has_quotes(None) is False

    def test_invalid_quote_format(self):
        """Test that invalid formats are not detected as quotes."""
        assert has_quotes("{quote:}") is False  # No ID
        assert has_quotes("{quote:abc}") is False  # Non-numeric
        assert has_quotes("quote:123") is False  # Missing braces


class TestResolveQuotes:
    """Test direct quote resolution with depth support."""

    @patch('backend.utils.quotes.get_quote_data')
    def test_no_quotes_returns_unchanged(self, mock_get_quote_data):
        """Test that content without quotes is returned unchanged."""
        content = "Hello world"
        result, resolved_ids = resolve_quotes(content, user_id=1)
        assert result == content
        assert resolved_ids == []
        mock_get_quote_data.assert_not_called()

    @patch('backend.utils.quotes.get_quote_data')
    def test_single_quote_resolution(self, mock_get_quote_data):
        """Test resolving a single quote."""
        mock_get_quote_data.return_value = {
            10: {
                "id": 10,
                "content": "Quoted content here",
                "username": "alice",
                "user_id": 2,
                "created_at": "2026-03-31T11:22:00Z",
            }
        }

        content = "See {quote:10} for details"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True)

        assert 10 in resolved_ids
        assert "Quoted content here" in result
        assert 'id="10"' in result
        assert 'author="alice"' in result
        # The quote's only temporal anchor: rendered like the thread's
        # message stamps (UTC when no timezone is given).
        assert 'created_at="2026-03-31 11:22 UTC"' in result

    @patch('backend.utils.quotes.get_quote_data')
    def test_llm_format_stamp_in_owner_timezone(self, mock_get_quote_data):
        """The creation stamp follows the conversation owner's timezone."""
        mock_get_quote_data.return_value = {
            10: {"id": 10, "content": "x", "username": "alice", "user_id": 2,
                 "created_at": "2026-03-31T11:22:00Z"}
        }
        result, _ = resolve_quotes("{quote:10}", user_id=1, for_llm=True,
                                   tz_name="Europe/Prague")
        assert 'created_at="2026-03-31 13:22 CEST"' in result

    @patch('backend.utils.quotes.get_quote_data')
    def test_llm_format_without_timestamp(self, mock_get_quote_data):
        """A missing created_at omits the attribute rather than lying."""
        mock_get_quote_data.return_value = {
            10: {"id": 10, "content": "x", "username": "alice", "user_id": 2}
        }
        result, _ = resolve_quotes("{quote:10}", user_id=1, for_llm=True)
        assert '<quoted_node id="10" author="alice">' in result
        assert "created_at" not in result

    @patch('backend.utils.quotes.get_quote_data')
    def test_inaccessible_quote(self, mock_get_quote_data):
        """Test handling of inaccessible quoted node."""
        mock_get_quote_data.return_value = {10: None}  # Not accessible

        content = "See {quote:10}"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True)

        assert "inaccessible" in result
        assert 10 not in resolved_ids

    @patch('backend.utils.quotes.get_quote_data')
    def test_recursive_resolution_depth_2(self, mock_get_quote_data):
        """Test recursive quote resolution at depth 2."""
        # Node 10 quotes Node 20
        mock_get_quote_data.side_effect = [
            {10: {"id": 10, "content": "A quotes {quote:20}", "username": "alice", "user_id": 1}},
            {20: {"id": 20, "content": "B's content", "username": "bob", "user_id": 2}},
        ]

        content = "Start {quote:10} end"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True, max_depth=3)

        assert 10 in resolved_ids
        assert 20 in resolved_ids
        assert "A quotes" in result
        assert "B's content" in result

    @patch('backend.utils.quotes.get_quote_data')
    def test_max_depth_limits_recursion(self, mock_get_quote_data):
        """Test that max_depth=1 prevents recursive resolution."""
        mock_get_quote_data.return_value = {
            10: {"id": 10, "content": "A quotes {quote:20}", "username": "alice", "user_id": 1}
        }

        content = "Start {quote:10} end"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True, max_depth=1)

        # Only node 10 should be resolved, {quote:20} should remain as placeholder
        assert 10 in resolved_ids
        assert 20 not in resolved_ids
        assert "{quote:20}" in result

    @patch('backend.utils.quotes.get_quote_data')
    def test_cycle_detection(self, mock_get_quote_data):
        """Test that circular references are detected and handled."""
        # Node 10 quotes Node 20, Node 20 quotes Node 10 (cycle)
        def mock_data(ids, user_id, as_ai=False, corpus=False,
                      for_model=False):
            data = {
                10: {"id": 10, "content": "A quotes {quote:20}", "username": "alice", "user_id": 1},
                20: {"id": 20, "content": "B quotes {quote:10}", "username": "bob", "user_id": 2},
            }
            return {id: data.get(id) for id in ids}

        mock_get_quote_data.side_effect = mock_data

        content = "Start {quote:10} end"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True, max_depth=5)

        # Should detect cycle and not infinite loop
        assert "circular reference" in result.lower()

    @patch('backend.utils.quotes.get_quote_data')
    def test_human_readable_format(self, mock_get_quote_data):
        """Test human-readable format (for_llm=False)."""
        mock_get_quote_data.return_value = {
            10: {"id": 10, "content": "Quoted text", "username": "alice", "user_id": 1,
                 "created_at": "2026-03-31T11:22:00Z"}
        }

        content = "See {quote:10}"
        result, _ = resolve_quotes(content, user_id=1, for_llm=False)

        assert "--- Quoted from @alice (node #10, 2026-03-31 11:22 UTC) ---" in result
        assert "--- End quote ---" in result


class TestExportQuoteResolver:
    """Test the ExportQuoteResolver for truncated exports."""

    def _create_mock_node(self, node_id, content, created_at, username="testuser"):
        """Helper to create a mock node."""
        node = MagicMock()
        node.id = node_id
        node.get_content.return_value = content
        node.created_at = created_at
        node.user = MagicMock()
        node.user.username = username
        return node

    def test_basic_truncation_without_quotes(self):
        """Test that truncation works correctly without quotes."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=100)

        now = datetime.utcnow()
        # Add nodes: newest first (will be sorted by resolver)
        # Each node ~25 tokens (100 chars / 4)
        resolver.add_node(1, now, "A" * 100)  # 25 tokens
        resolver.add_node(2, now - timedelta(hours=1), "B" * 100)  # 25 tokens
        resolver.add_node(3, now - timedelta(hours=2), "C" * 100)  # 25 tokens
        resolver.add_node(4, now - timedelta(hours=3), "D" * 100)  # 25 tokens
        resolver.add_node(5, now - timedelta(hours=4), "E" * 100)  # 25 tokens

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        # Should include ~4 nodes (100 tokens budget, 25 each)
        assert len(included_ids) == 4
        # Newest nodes should be included
        assert 1 in included_ids
        assert 2 in included_ids
        assert 3 in included_ids
        assert 4 in included_ids
        # Oldest node should be excluded
        assert 5 not in included_ids

    def test_quote_resolved_by_reference(self):
        """Test that quotes are resolved by reference when quoted node is in export."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=200)

        now = datetime.utcnow()
        # Node 1 (newest) quotes Node 2, both fit in budget
        resolver.add_node(1, now, "A says {quote:2}")  # ~6 tokens
        resolver.add_node(2, now - timedelta(hours=1), "B content")  # ~3 tokens

        resolver.resolve()
        included_ids, embedded_quotes, _ = resolver.get_resolution_result()

        # Both nodes should be included
        assert 1 in included_ids
        assert 2 in included_ids
        # No embedding needed - node 2 is already in export
        assert 1 not in embedded_quotes or 2 not in embedded_quotes.get(1, {})

    def test_quote_embedded_when_not_in_export(self):
        """Test that quotes are embedded when quoted node is truncated out."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=50)

        now = datetime.utcnow()
        # Node 1 (newest) quotes Node 3 (oldest, will be truncated)
        resolver.add_node(1, now, "A says {quote:3}")  # ~6 tokens
        resolver.add_node(2, now - timedelta(hours=1), "B" * 100)  # ~25 tokens
        resolver.add_node(3, now - timedelta(hours=2), "C" * 100)  # ~25 tokens (truncated)

        # Mock _get_node_metadata to return data for node 3
        def mock_get_metadata(node_id):
            # Use cached data first (nodes we added)
            if node_id in resolver._node_cache:
                return resolver._node_cache[node_id]
            # For external nodes, return mock data
            if node_id == 3:
                return {
                    'tokens': 10,
                    'quote_ids': [],
                    'content': 'Old content',
                    'username': 'olduser'
                }
            return None

        resolver._get_node_metadata = mock_get_metadata

        resolver.resolve()
        included_ids, embedded_quotes, _ = resolver.get_resolution_result()

        # Node 1 and 2 should be included initially
        assert 1 in included_ids
        # Node 3 was truncated but then its content was embedded into node 1
        # So node 3's ID should now be in included_ids (content is present via embedding)
        assert 3 in included_ids
        # Embedding should be recorded
        assert 1 in embedded_quotes
        assert 3 in embedded_quotes[1]

    def test_nested_quotes_in_export(self):
        """Test that nested quotes are handled correctly."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=50)

        now = datetime.utcnow()
        # Only node 1 fits initially, quotes node 2 which quotes node 3
        resolver.add_node(1, now, "A says {quote:2}")  # ~6 tokens

        # Mock _get_node_metadata to return data for nodes 2 and 3
        def mock_get_metadata(node_id):
            if node_id in resolver._node_cache:
                return resolver._node_cache[node_id]
            if node_id == 2:
                return {
                    'tokens': 15,
                    'quote_ids': [3],  # Node 2 quotes Node 3
                    'content': 'B quotes {quote:3}',
                    'username': 'user2'
                }
            elif node_id == 3:
                return {
                    'tokens': 10,
                    'quote_ids': [],
                    'content': 'C final content',
                    'username': 'user3'
                }
            return None

        resolver._get_node_metadata = mock_get_metadata

        resolver.resolve()
        included_ids, embedded_quotes, _ = resolver.get_resolution_result()

        # All three nodes should be marked as included (content present)
        assert 1 in included_ids
        assert 2 in included_ids  # Embedded into node 1
        assert 3 in included_ids  # Inherited from node 2's quotes, also embedded

    def test_chronological_sort_order(self):
        """Test that chronological=True selects oldest nodes first."""
        resolver = ExportQuoteResolver(
            user_id=1, max_tokens=100, chronological=True
        )

        now = datetime.utcnow()
        # Add 5 nodes, each ~25 tokens; budget fits 4
        resolver.add_node(1, now, "A" * 100)  # newest
        resolver.add_node(2, now - timedelta(hours=1), "B" * 100)
        resolver.add_node(3, now - timedelta(hours=2), "C" * 100)
        resolver.add_node(4, now - timedelta(hours=3), "D" * 100)
        resolver.add_node(5, now - timedelta(hours=4), "E" * 100)  # oldest

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        # With chronological=True, oldest nodes get priority
        assert 5 in included_ids  # oldest — should be included
        assert 4 in included_ids
        assert 3 in included_ids
        assert 2 in included_ids
        # newest node should be excluded (doesn't fit)
        assert 1 not in included_ids

    def test_default_sort_unchanged(self):
        """Test that default (no chronological) keeps newest-first ordering."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=100)

        now = datetime.utcnow()
        resolver.add_node(1, now, "A" * 100)
        resolver.add_node(2, now - timedelta(hours=1), "B" * 100)
        resolver.add_node(3, now - timedelta(hours=2), "C" * 100)
        resolver.add_node(4, now - timedelta(hours=3), "D" * 100)
        resolver.add_node(5, now - timedelta(hours=4), "E" * 100)

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        # Default: newest nodes get priority
        assert 1 in included_ids
        assert 2 in included_ids
        assert 3 in included_ids
        assert 4 in included_ids
        assert 5 not in included_ids

    def test_chronological_get_included_entries(self):
        """Test that get_included_entries() excludes embedded dependency nodes."""
        resolver = ExportQuoteResolver(
            user_id=1, max_tokens=200, chronological=True
        )

        now = datetime.utcnow()
        # Node 5 (oldest) quotes Node 1 (newest, which may not be in budget)
        resolver.add_node(5, now - timedelta(hours=4), "Old says {quote:99}")
        resolver.add_node(4, now - timedelta(hours=3), "D" * 40)
        resolver.add_node(3, now - timedelta(hours=2), "C" * 40)

        # Mock _get_node_metadata for quoted node 99 (external)
        def mock_get_metadata(node_id):
            if node_id in resolver._node_cache:
                return resolver._node_cache[node_id]
            if node_id == 99:
                return {
                    'tokens': 10,
                    'quote_ids': [],
                    'content': 'External content',
                    'username': 'external'
                }
            return None

        resolver._get_node_metadata = mock_get_metadata

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()
        included_entries = resolver.get_included_entries()
        entry_ids = {e.node_id for e in included_entries}

        # Node 99 should be in included_ids (embedded) but NOT in entries
        assert 99 in included_ids
        assert 99 not in entry_ids

        # Directly-selected nodes should be in both
        assert 5 in included_ids
        assert 5 in entry_ids

    def test_empty_resolver(self):
        """Test resolver with no nodes."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=100)
        resolver.resolve()
        included_ids, embedded_quotes, ai_blocked_ids = resolver.get_resolution_result()

        assert included_ids == set()
        assert embedded_quotes == {}
        assert ai_blocked_ids == set()


class TestResolveQuotesForExport:
    """Test the final export rendering function."""

    def setup_method(self):
        """Set up mock Node for each test."""
        # Patch backend.models in sys.modules so that lazy imports
        # inside resolve_quotes_for_export pick up the mock.
        self._patcher = patch.dict(
            sys.modules, {'backend.models': mock_models}
        )
        self._patcher.start()
        # Configure the mock Node in backend.models
        self.mock_node = MagicMock()
        self.mock_node.user.username = "alice"
        self.mock_node.created_at = datetime(2026, 3, 31, 11, 22)
        mock_models.Node.query.get.return_value = self.mock_node

    def teardown_method(self):
        self._patcher.stop()

    def test_no_quotes_unchanged(self):
        """Test that content without quotes is unchanged."""
        content = "No quotes here"
        result = resolve_quotes_for_export(content, node_id=1, embedded_quotes={}, user_id=1)
        assert result == content

    def test_embedded_quote_rendered(self):
        """Test that embedded quotes are rendered with content."""
        embedded_quotes = {
            1: {10: "This is the quoted content"}
        }

        content = "See {quote:10} for details"
        result = resolve_quotes_for_export(content, node_id=1, embedded_quotes=embedded_quotes, user_id=1)

        assert "This is the quoted content" in result
        assert "--- Quoted from @alice (node #10, 2026-03-31 11:22 UTC) ---" in result

    def test_reference_quote_rendered(self):
        """Test that non-embedded quotes show reference marker."""
        content = "See {quote:10}"
        result = resolve_quotes_for_export(content, node_id=1, embedded_quotes={}, user_id=1)

        assert "[See node #10 in export]" in result

    def test_nested_embedded_quotes(self):
        """Test that nested quotes in embedded content are also resolved."""
        # Node 1 embeds Node 10, which has a quote of Node 20 (also embedded in node 1)
        embedded_quotes = {
            1: {
                10: "A quotes {quote:20}",
                20: "B final content"
            }
        }

        content = "Start {quote:10} end"
        result = resolve_quotes_for_export(content, node_id=1, embedded_quotes=embedded_quotes, user_id=1)

        assert "A quotes" in result
        assert "B final content" in result

    def test_circular_reference_in_rendering(self):
        """Test that circular references in embedded quotes are handled."""
        # Circular: Node 1 embeds Node 10 which quotes Node 10
        embedded_quotes = {
            1: {
                10: "A quotes {quote:10}"  # Self-reference
            }
        }

        content = "Start {quote:10} end"
        result = resolve_quotes_for_export(content, node_id=1, embedded_quotes=embedded_quotes, user_id=1)

        # Should not infinite loop, should show circular reference message
        assert "Circular reference" in result or "A quotes" in result


class TestIntegration:
    """Integration tests combining multiple components."""

    @patch('backend.utils.quotes.get_quote_data')
    def test_depth_3_chain(self, mock_get_quote_data):
        """Test a chain of 3 nested quotes (A -> B -> C -> D)."""
        def mock_data(ids, user_id, as_ai=False, corpus=False,
                      for_model=False):
            data = {
                1: {"id": 1, "content": "A quotes {quote:2}", "username": "a", "user_id": 1},
                2: {"id": 2, "content": "B quotes {quote:3}", "username": "b", "user_id": 1},
                3: {"id": 3, "content": "C quotes {quote:4}", "username": "c", "user_id": 1},
                4: {"id": 4, "content": "D final", "username": "d", "user_id": 1},
            }
            return {id: data.get(id) for id in ids}

        mock_get_quote_data.side_effect = mock_data

        # With depth 3, should resolve A -> B -> C, but not D
        content = "{quote:1}"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True, max_depth=3)

        assert 1 in resolved_ids
        assert 2 in resolved_ids
        assert 3 in resolved_ids
        # Node 4 should NOT be resolved (depth limit reached)
        assert 4 not in resolved_ids
        assert "{quote:4}" in result  # Placeholder remains

    @patch('backend.utils.quotes.get_quote_data')
    def test_depth_4_chain(self, mock_get_quote_data):
        """Test that depth 4 resolves the full chain."""
        def mock_data(ids, user_id, as_ai=False, corpus=False,
                      for_model=False):
            data = {
                1: {"id": 1, "content": "A quotes {quote:2}", "username": "a", "user_id": 1},
                2: {"id": 2, "content": "B quotes {quote:3}", "username": "b", "user_id": 1},
                3: {"id": 3, "content": "C quotes {quote:4}", "username": "c", "user_id": 1},
                4: {"id": 4, "content": "D final", "username": "d", "user_id": 1},
            }
            return {id: data.get(id) for id in ids}

        mock_get_quote_data.side_effect = mock_data

        content = "{quote:1}"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True, max_depth=4)

        assert 1 in resolved_ids
        assert 2 in resolved_ids
        assert 3 in resolved_ids
        assert 4 in resolved_ids
        assert "D final" in result
        assert "{quote:" not in result  # All placeholders resolved


class TestAiUsageFiltering:
    """Test ai_usage checks on quoted content."""

    @patch('backend.utils.quotes.get_quote_data')
    def test_resolve_quotes_blocks_ai_usage_none_for_llm(self, mock_get_quote_data):
        """Test that for_llm=True blocks quotes with ai_usage='none'."""
        mock_get_quote_data.return_value = {
            10: {
                "id": 10,
                "content": "Secret content",
                "username": "alice",
                "user_id": 2,
                "ai_usage": "none",
            }
        }

        content = "See {quote:10} for details"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True)

        assert "AI usage not permitted by author" in result
        assert "Secret content" not in result
        assert 10 not in resolved_ids

    @patch('backend.utils.quotes.get_quote_data')
    def test_resolve_quotes_allows_ai_usage_chat_for_llm(self, mock_get_quote_data):
        """Test that for_llm=True allows quotes with ai_usage='chat'."""
        mock_get_quote_data.return_value = {
            10: {
                "id": 10,
                "content": "Public content",
                "username": "alice",
                "user_id": 2,
                "ai_usage": "chat",
            }
        }

        content = "See {quote:10}"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=True)

        assert "Public content" in result
        assert 10 in resolved_ids

    @patch('backend.utils.quotes.get_quote_data')
    def test_resolve_quotes_allows_ai_usage_none_for_human(self, mock_get_quote_data):
        """Test that for_llm=False does NOT block ai_usage='none' (human export)."""
        mock_get_quote_data.return_value = {
            10: {
                "id": 10,
                "content": "Secret content",
                "username": "alice",
                "user_id": 2,
                "ai_usage": "none",
            }
        }

        content = "See {quote:10}"
        result, resolved_ids = resolve_quotes(content, user_id=1, for_llm=False)

        assert "Secret content" in result
        assert "AI usage not permitted" not in result
        assert 10 in resolved_ids

    @patch('backend.utils.quotes.get_quote_data')
    def test_resolve_quotes_blocks_nested_ai_usage_none(self, mock_get_quote_data):
        """Test that nested quotes with ai_usage='none' are also blocked."""
        def mock_data(ids, user_id, as_ai=False, corpus=False,
                      for_model=False):
            data = {
                10: {
                    "id": 10, "content": "A quotes {quote:20}",
                    "username": "alice", "user_id": 1, "ai_usage": "chat",
                },
                20: {
                    "id": 20, "content": "Secret nested content",
                    "username": "bob", "user_id": 2, "ai_usage": "none",
                },
            }
            return {id: data.get(id) for id in ids}

        mock_get_quote_data.side_effect = mock_data

        content = "{quote:10}"
        result, resolved_ids = resolve_quotes(
            content, user_id=1, for_llm=True, max_depth=3
        )

        assert 10 in resolved_ids
        assert 20 not in resolved_ids
        assert "A quotes" in result
        assert "Secret nested content" not in result
        assert "AI usage not permitted by author" in result

    def test_export_resolver_blocks_ai_usage_none(self):
        """Test ExportQuoteResolver with filter_ai_usage=True skips ai_usage='none'."""
        resolver = ExportQuoteResolver(
            user_id=1, max_tokens=200, filter_ai_usage=True
        )

        now = datetime.utcnow()
        # Node 1 quotes external Node 99 (ai_usage='none')
        resolver.add_node(1, now, "A says {quote:99}")

        # Replace _get_node_metadata entirely — the original would hit the DB
        def mock_get_metadata(node_id):
            cached = resolver._node_cache.get(node_id)
            if cached is not None:
                return cached
            if node_id == 99:
                # Simulate a node with ai_usage='none' by adding to blocked set
                resolver._ai_blocked_ids.add(99)
                return None
            return None

        resolver._get_node_metadata = mock_get_metadata

        resolver.resolve()
        included_ids, embedded_quotes, ai_blocked_ids = resolver.get_resolution_result()

        assert 1 in included_ids
        assert 99 not in included_ids
        assert 99 in ai_blocked_ids
        # Should NOT have embedded the content
        assert 99 not in embedded_quotes.get(1, {})

    def test_export_resolver_no_filter_returns_empty_blocked(self):
        """Test ExportQuoteResolver without filter returns empty ai_blocked_ids."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=200)

        now = datetime.utcnow()
        resolver.add_node(1, now, "Simple content")

        resolver.resolve()
        _, _, ai_blocked_ids = resolver.get_resolution_result()
        assert ai_blocked_ids == set()

    def test_resolve_quotes_for_export_blocks_ai_blocked_ids(self):
        """Test resolve_quotes_for_export replaces blocked quotes."""
        embedded_quotes = {
            1: {10: "This should not appear"}
        }
        ai_blocked_ids = {10}

        content = "See {quote:10}"
        result = resolve_quotes_for_export(
            content, node_id=1, embedded_quotes=embedded_quotes,
            user_id=1, ai_blocked_ids=ai_blocked_ids
        )

        assert "AI usage not permitted by author" in result
        assert "This should not appear" not in result

    def test_resolve_quotes_for_export_no_blocked_ids(self):
        """Test resolve_quotes_for_export works normally without blocked IDs."""
        mock_node = MagicMock()
        mock_node.user.username = "alice"
        mock_models.Node.query.get.return_value = mock_node

        embedded_quotes = {
            1: {10: "Embedded content"}
        }

        content = "See {quote:10}"
        with patch.dict(sys.modules, {'backend.models': mock_models}):
            result = resolve_quotes_for_export(
                content, node_id=1, embedded_quotes=embedded_quotes,
                user_id=1, ai_blocked_ids=None
            )

        assert "Embedded content" in result
        assert "AI usage not permitted" not in result


class TestExportPromptResolver:
    """Test ExportQuoteResolver with system prompt references."""

    def test_basic_prompt_overhead(self):
        """Prompt preamble tokens reduce budget for regular nodes."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=100)

        now = datetime.utcnow()
        # System prompt node with large prompt content
        resolver.add_node(
            1, now, "",
            user_prompt_id=42,
            prompt_content="P" * 200,  # ~50 tokens preamble
            prompt_label="Reflect v1",
        )
        # Regular nodes ~25 tokens each
        resolver.add_node(2, now - timedelta(hours=1), "B" * 100)
        resolver.add_node(3, now - timedelta(hours=2), "C" * 100)
        resolver.add_node(4, now - timedelta(hours=3), "D" * 100)

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        # Prompt ref node is tiny (~5 tokens) but preamble costs ~50,
        # so fewer regular nodes fit.
        assert 1 in included_ids
        assert 42 in resolver.referenced_prompt_ids

    def test_prompt_pushed_out_by_truncation(self):
        """When a prompt node is truncated out, its prompt_id leaves referenced set."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=60)

        now = datetime.utcnow()
        # Regular node takes most of the budget
        resolver.add_node(1, now, "A" * 200)  # ~50 tokens
        # Prompt node is older, gets pushed out
        resolver.add_node(
            2, now - timedelta(hours=1), "",
            user_prompt_id=42,
            prompt_content="P" * 100,
            prompt_label="Reflect v1",
        )

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        assert 1 in included_ids
        assert 2 not in included_ids
        assert 42 not in resolver.referenced_prompt_ids

    def test_multiple_prompt_versions(self):
        """Different prompt versions tracked independently."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=200)

        now = datetime.utcnow()
        resolver.add_node(
            1, now, "",
            user_prompt_id=10,
            prompt_content="Prompt A" * 5,
            prompt_label="Reflect v1",
        )
        resolver.add_node(
            2, now - timedelta(hours=1), "",
            user_prompt_id=20,
            prompt_content="Prompt B" * 5,
            prompt_label="Orient v1",
        )
        resolver.add_node(3, now - timedelta(hours=2), "Regular" * 10)

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        assert 1 in included_ids
        assert 2 in included_ids
        assert 10 in resolver.referenced_prompt_ids
        assert 20 in resolver.referenced_prompt_ids

    def test_prompt_overhead_causes_cascade(self):
        """Prompt preamble pushes out nodes, removing a prompt reference."""
        # Budget fits 2 regular nodes OR 1 regular + 1 prompt (with overhead)
        resolver = ExportQuoteResolver(user_id=1, max_tokens=55)

        now = datetime.utcnow()
        # Regular node ~25 tokens
        resolver.add_node(1, now, "A" * 100)
        # Second regular node ~25 tokens (total 50, fits)
        resolver.add_node(2, now - timedelta(hours=1), "B" * 100)
        # Prompt node — tiny base but 40-token preamble
        resolver.add_node(
            3, now - timedelta(hours=2), "",
            user_prompt_id=42,
            prompt_content="P" * 160,  # ~40 token overhead
            prompt_label="Reflect v1",
        )

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        # Node 3 should be truncated out (budget can't fit its overhead)
        assert 1 in included_ids
        assert 2 in included_ids
        assert 3 not in included_ids
        assert 42 not in resolver.referenced_prompt_ids

    def test_no_prompt_nodes_unchanged(self):
        """Existing behavior unchanged when no nodes have user_prompt_id."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=100)

        now = datetime.utcnow()
        resolver.add_node(1, now, "A" * 100)
        resolver.add_node(2, now - timedelta(hours=1), "B" * 100)

        resolver.resolve()
        included_ids, _, _ = resolver.get_resolution_result()

        assert 1 in included_ids
        assert 2 in included_ids
        assert resolver.referenced_prompt_ids == set()

    def test_get_prompt_preamble(self):
        """Preamble text is correctly built from referenced prompts."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=500)

        now = datetime.utcnow()
        resolver.add_node(
            1, now, "",
            user_prompt_id=42,
            prompt_content="You are a reflective writing coach.",
            prompt_label="Reflect v1",
        )
        resolver.add_node(2, now - timedelta(hours=1), "User text")

        resolver.resolve()
        preamble = resolver.get_prompt_preamble()

        assert "System Prompts Referenced" in preamble
        assert "reflective writing coach" in preamble
        assert "ref #42" in preamble

    @patch.object(ExportQuoteResolver, '_artifact_is_own', return_value=True)
    @patch.object(ExportQuoteResolver, '_load_artifact_content', return_value="mocked")
    def test_artifacts_tracked_in_referenced(self, _mock_load, _mock_own):
        """Artifact tuples are tracked in referenced_artifacts after resolve."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=500)

        now = datetime.utcnow()
        resolver.add_node(
            1, now, "",
            user_prompt_id=42,
            prompt_content="Prompt content",
            prompt_label="Reflect v1",
            artifacts=[("prompt", 42), ("profile", 7), ("todo", 3)],
        )
        resolver.add_node(2, now - timedelta(hours=1), "User text")

        resolver.resolve()

        assert 42 in resolver.referenced_artifacts["prompt"]
        assert 7 in resolver.referenced_artifacts["profile"]
        assert 3 in resolver.referenced_artifacts["todo"]

    @patch.object(ExportQuoteResolver, '_artifact_is_own', return_value=True)
    @patch.object(ExportQuoteResolver, '_load_artifact_content', return_value="mocked")
    def test_artifacts_not_referenced_when_truncated(self, _mock_load, _mock_own):
        """Artifacts from truncated nodes are not in referenced_artifacts."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=30)

        now = datetime.utcnow()
        # Newest node takes most budget
        resolver.add_node(1, now, "A" * 100)
        # Older node with artifacts gets truncated
        resolver.add_node(
            2, now - timedelta(hours=1), "",
            user_prompt_id=42,
            prompt_content="P" * 200,
            prompt_label="Reflect v1",
            artifacts=[("prompt", 42), ("profile", 7)],
        )

        resolver.resolve()

        assert 42 not in resolver.referenced_artifacts.get("prompt", set())
        assert 7 not in resolver.referenced_artifacts.get("profile", set())

    @patch.object(ExportQuoteResolver, '_load_artifact_content', return_value="mocked")
    def test_another_users_pinned_versions_are_not_referenced(self, _mock_load):
        """A node by another author pins that author's versions; the
        export of user 1 references only user 1's own."""
        resolver = ExportQuoteResolver(user_id=1, max_tokens=500)
        owners = {("profile", 7): 2, ("todo", 3): 2, ("todo", 4): 1}
        resolver._artifact_is_own = (
            lambda atype, aid: owners[(atype, aid)] == resolver.user_id)

        now = datetime.utcnow()
        resolver.add_node(
            1, now, "",
            user_prompt_id=42,
            prompt_content="Prompt content",
            prompt_label="Reflect v1",
            artifacts=[("prompt", 42), ("profile", 7), ("todo", 3)],
        )
        resolver.add_node(2, now - timedelta(hours=1), "User text",
                          artifacts=[("todo", 4)])

        resolver.resolve()

        assert 42 in resolver.referenced_artifacts["prompt"]
        assert resolver.referenced_artifacts["profile"] == set()
        assert resolver.referenced_artifacts["todo"] == {4}
        assert "mocked" in resolver.get_artifacts_preamble()
        assert ("profile", 7) not in resolver._artifact_contents
