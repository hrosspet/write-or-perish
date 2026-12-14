package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.LooreJson

/**
 * Decodes `GET /api/nodes/<id>` without a JSON parser's nesting limit (port of
 * `NodeTreeDecoding.swift`).
 *
 * The answer nests the whole reply tree, two JSON levels per tree level, and
 * kotlinx.serialization's parser refuses input nested that deep ("too nested
 * and may be impossible to parse without stack overflow"). An iterative scan
 * cuts every node's `children` array out of the text, which leaves one
 * shallow JSON object per node; those are parsed one by one and the tree is
 * rebuilt bottom-up. No step recurses on the tree depth.
 */
object NodeTreeDecoding {
    /** One node object in the answer: its range, its `children` array's range, and its parent piece (null: the focal node's child). */
    private class Piece(val start: Int, val parent: Int?) {
        var end = 0
        var childrenStart = -1
        var childrenEnd = -1
    }

    private class Frame(val isObject: Boolean, val openedAt: Int = 0) {
        /** Objects: the next string is a key. */
        var expectsKey = false
        /** Objects: the last key read was `children`. */
        var keyIsChildren = false
        /** Objects that are nodes: [ROOT] for the focal node, else the piece index. */
        var node: Int? = null
        /** Arrays: the `children` array of this node. */
        var childrenOf: Int? = null
    }

    private const val ROOT = -1

    fun decodeNodeDetail(text: String): NodeDetail {
        val scanned = scan(text) ?: return NodeDetail.from(LooreJson.parseObject(text))
        val (root, pieces) = scanned
        val focal = LooreJson.parseObject(shallow(text, root))
        val objects: List<JsonObject?> = pieces.map { runCatching { LooreJson.parseObject(shallow(text, it)) }.getOrNull() }

        val childIndices = Array(pieces.size) { mutableListOf<Int>() }
        val rootChildren = mutableListOf<Int>()
        pieces.forEachIndexed { i, piece -> if (piece.parent != null) childIndices[piece.parent] += i else rootChildren += i }

        // Pieces are in document order, so a node's descendants come after it:
        // building from the last piece back finishes each subtree before its parent.
        val built = arrayOfNulls<TreeNode>(pieces.size)
        for (i in pieces.indices.reversed()) {
            val o = objects[i] ?: continue
            built[i] = runCatching { TreeNode.shallow(o, children(childIndices[i], built)) }.getOrNull()
        }
        return NodeDetail.from(focal, children(rootChildren, built))
    }

    /** The nodes at [indices]; none when one of them did not read (the whole array is dropped, as on the iPhone). */
    private fun children(indices: List<Int>, built: Array<TreeNode?>): List<TreeNode> {
        val out = ArrayList<TreeNode>(indices.size)
        for (i in indices) out += built[i] ?: return emptyList()
        return out
    }

    /** The piece's text with its `children` array replaced by `[]`. */
    private fun shallow(text: String, piece: Piece): String {
        if (piece.childrenStart < 0) return text.substring(piece.start, piece.end)
        return text.substring(piece.start, piece.childrenStart) + "[]" + text.substring(piece.childrenEnd, piece.end)
    }

    /**
     * Finds the focal node object and every node object inside a `children`
     * array. Null when the text is not one well-formed JSON object.
     */
    private fun scan(text: String): Pair<Piece, List<Piece>>? {
        var root: Piece? = null
        val pieces = mutableListOf<Piece>()
        val stack = ArrayList<Frame>()
        var i = 0
        val n = text.length
        while (i < n) {
            when (text[i]) {
                '"' -> {
                    val start = i + 1
                    i += 1
                    while (i < n && text[i] != '"') i += if (text[i] == '\\') 2 else 1
                    if (i >= n) return null
                    val last = stack.lastOrNull()
                    if (last != null && last.isObject && last.expectsKey) {
                        last.expectsKey = false
                        last.keyIsChildren = text.regionMatches(start, "children", 0, 8) && i - start == 8
                    }
                }
                '{' -> {
                    val frame = Frame(isObject = true).apply { expectsKey = true }
                    if (stack.isEmpty()) {
                        if (root != null) return null
                        root = Piece(i, null)
                        frame.node = ROOT
                    } else {
                        val owner = stack.last().childrenOf
                        if (owner != null) {
                            frame.node = pieces.size
                            pieces += Piece(i, if (owner == ROOT) null else owner)
                        }
                    }
                    stack += frame
                }
                '[' -> {
                    if (stack.isEmpty()) return null
                    val frame = Frame(isObject = false, openedAt = i)
                    val parent = stack.last()
                    if (parent.isObject && parent.keyIsChildren) parent.node?.let { frame.childrenOf = it }
                    stack += frame
                }
                '}' -> {
                    val frame = stack.removeLastOrNull() ?: return null
                    if (!frame.isObject) return null
                    frame.node?.let { node -> if (node == ROOT) root?.end = i + 1 else pieces[node].end = i + 1 }
                }
                ']' -> {
                    val frame = stack.removeLastOrNull() ?: return null
                    if (frame.isObject) return null
                    frame.childrenOf?.let { owner ->
                        val piece = if (owner == ROOT) root else pieces[owner]
                        piece?.childrenStart = frame.openedAt
                        piece?.childrenEnd = i + 1
                    }
                }
                ',' -> {
                    val last = stack.lastOrNull()
                    if (last != null && last.isObject) {
                        last.expectsKey = true
                        last.keyIsChildren = false
                    }
                }
            }
            i += 1
        }
        val r = root ?: return null
        if (stack.isNotEmpty() || r.end <= 0) return null
        return r to pieces
    }
}
