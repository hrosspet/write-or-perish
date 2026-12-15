package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Port of `ProposalParserTests` (the web's `ProposalInline` jest cases). */
class ProposalParserTest {
    private val P = ProposalParser

    @Test
    fun feedbackCategoryTakesTheFirstLineOnly() {
        val text = listOf(
            "### Feedback", "The text mode feels clean and fast.", "### Feedback category", "praise", "",
            "Take a look and let me know — once you confirm I'll send it.",
        ).joinToString("\n")
        val parsed = P.parseOrientResponse(text)
        assertEquals("The text mode feels clean and fast.", parsed.feedback)
        assertEquals("praise", parsed.feedbackCategory)
    }

    @Test
    fun issueCategoryTakesTheFirstLineOnly() {
        val text = listOf("### Issue Title", "Add dark mode toggle", "### Description", "Users want a dark mode.", "### Category",
            "enhancement", "", "Want me to file this?").joinToString("\n")
        assertEquals("enhancement", P.parseOrientResponse(text).issueCategory)
    }

    @Test
    fun stripKeepsIntroAndTrailingCommentaryAfterFeedbackCategory() {
        val text = listOf("That's great to hear — I'll draft that for you now.", "", "### Feedback", "The voice mode feels genuinely magical.",
            "", "### Feedback category", "praise", "", "Let me know if that captures it.").joinToString("\n")
        val body = P.stripProposalSections(text)
        assertTrue(body.contains("That's great to hear"))
        assertTrue(body.contains("Let me know if that captures it."))
        assertFalse(body.contains("### Feedback"))
        assertFalse(body.contains("genuinely magical"))
        assertFalse(Regex("""(^|\n)praise(\n|$)""").containsMatchIn(body))
    }

    @Test
    fun stripKeepsTrailingCommentaryAfterIssueCategory() {
        val text = listOf("Here is the issue I drafted.", "### Issue Title", "Add dark mode", "### Description", "Users want dark mode.",
            "### Category", "enhancement", "", "Sound right?").joinToString("\n")
        val body = P.stripProposalSections(text)
        assertTrue(body.contains("Here is the issue I drafted."))
        assertTrue(body.contains("Sound right?"))
        assertFalse(body.contains("### Category"))
        assertFalse(body.contains("Add dark mode"))
    }

    @Test
    fun splitSeparatesLeadInFromTrailingCommentary() {
        val text = listOf("Glad you're enjoying it.", "", "### Feedback", "Love the voice mode.", "", "### Feedback category", "praise", "",
            "Thanks for building this!").joinToString("\n")
        assertEquals("Glad you're enjoying it." to "Thanks for building this!", P.splitProposalText(text))
    }

    @Test
    fun splitReturnsEmptyAfterWithoutTrailingCommentary() {
        val text = listOf("Here is the issue.", "### Issue Title", "Add dark mode", "### Category", "enhancement").joinToString("\n")
        assertEquals("Here is the issue." to "", P.splitProposalText(text))
    }

    private val multiShare = listOf(
        "Two pieces, as you asked.", "", ":::share insight", "### On attention", "", "First post, with its own markdown headings.", ":::", "",
        "And the second:", "", ":::share exploration", "Second post body.", ":::", "", "Say the word.",
    ).joinToString("\n")

    @Test
    fun parseShareBlocksHandlesMultipleBlocksAndInnerHeadings() {
        val shares = P.parseShareBlocks(multiShare)
        assertEquals(2, shares.size)
        assertTrue(shares[0].content.startsWith("### On attention"))
        assertEquals("insight", shares[0].type)
        assertEquals("Second post body.", shares[1].content)
        assertEquals("exploration", shares[1].type)
    }

    @Test
    fun parseShareBlocksUnclosedFenceRunsToEndAndLegacyHeadingsFallBack() {
        assertEquals(listOf(ProposalParser.ShareBlock("no closing fence", "need")), P.parseShareBlocks("lead-in\n\n:::share need\nno closing fence"))
        assertEquals(listOf(ProposalParser.ShareBlock("old style body", "need")), P.parseShareBlocks("### Share\nold style body\n### Share type\nneed"))
    }

    @Test
    fun hasShareBlocksMatchesFencesOnlyAndHasProposalSectionsIncludesThem() {
        assertTrue(P.hasShareBlocks(multiShare))
        assertFalse(P.hasShareBlocks("prose about :::share syntax"))
        assertFalse(P.hasShareBlocks("### Share\nlegacy"))
        assertTrue(P.hasProposalSections(":::share\nbody\n:::"))
    }

    @Test
    fun splitExcludesShareFences() {
        val (before, after) = P.splitProposalText(multiShare)
        assertEquals("Two pieces, as you asked.", before)
        assertTrue(after.contains("And the second:"))
        assertTrue(after.contains("Say the word."))
        assertFalse(after.contains(":::"))
        assertFalse(after.contains("Second post body."))
    }

    @Test
    fun aLeadInStartingWithNotedIsNotAPhantomTodoNote() {
        val parsed = P.parseOrientResponse("Noted both — worth keeping.\n\n:::share insight\n### Inner\nbody\n:::\n\nDone.")
        assertNull(parsed.note)
        assertNull(parsed.completed)
    }

    @Test
    fun headingsInsideAShareBodyDoNotTriggerOtherSections() {
        val text = "Lead.\n\n:::share insight\n### Completed\n- x\n\n### Feedback\ny\n:::"
        val parsed = P.parseOrientResponse(text)
        assertNull(parsed.completed)
        assertNull(parsed.feedback)
        assertTrue(P.hasProposalSections(text))
    }

    @Test
    fun aStandaloneNoteishHeadingStaysVisibleInTheProse() {
        val text = listOf("Lead-in.", "### A note on process", "keep this visible", "", ":::share insight", "share body", ":::").joinToString("\n")
        val (before, after) = P.splitProposalText(text)
        assertTrue((before + after).contains("### A note on process"))
        assertTrue((before + after).contains("keep this visible"))
        assertFalse((before + after).contains("share body"))
    }

    @Test
    fun aNoteSectionBelongsToTheTodoCardWhenTaskSectionsExist() {
        assertEquals("Intro." to "", P.splitProposalText("Intro.\n### Completed\n- a\n### Note\nnice work"))
    }

    @Test
    fun aShareOnlySplitLeavesTheNodesOwnHeadingsInTheProse() {
        val text = listOf("### My own heading", "my prose", ":::share insight", "the share", ":::", "closing thought").joinToString("\n")
        val (before, after) = P.splitProposalText(text, shareOnly = true)
        assertTrue(before.contains("### My own heading"))
        assertTrue(before.contains("my prose"))
        assertEquals("closing thought", after)
        assertFalse((before + after).contains("the share"))
    }

    private val newTasksOnly = listOf("Lead-in.", "", "### New Tasks", "- write the intro", "- call the bank", "", "### Note", "Good momentum.")
        .joinToString("\n")

    @Test
    fun tickingWithNoCompletedSectionCreatesOneAboveNewTasks() {
        val ticked = P.moveProposalItem(newTasksOnly, "write the intro", "new task", "completed")
        assertEquals(
            listOf("Lead-in.", "", "### Completed", "- write the intro", "", "### New Tasks", "- call the bank", "", "### Note", "Good momentum.")
                .joinToString("\n"),
            ticked,
        )
        val parsed = P.parseOrientResponse(ticked)
        assertEquals("- write the intro", parsed.completed)
        assertEquals("- call the bank", parsed.newTasks)
    }

    @Test
    fun untickingMovesTheTaskBackToNewTasks() {
        val ticked = P.moveProposalItem(newTasksOnly, "write the intro", "new task", "completed")
        val unticked = P.moveProposalItem(ticked, "write the intro", "completed", "new task", prepend = true)
        val parsed = P.parseOrientResponse(unticked)
        assertTrue(parsed.completed.isNullOrEmpty())
        assertEquals("- write the intro\n- call the bank", parsed.newTasks)
        assertEquals("Good momentum.", parsed.note)
    }

    @Test
    fun untickingWithNoNewTasksSectionCreatesOneBelowCompleted() {
        val text = listOf("### Completed", "- ship it", "- reply to Ana", "", "### Priority Order", "1. Reply to Ana — quick win").joinToString("\n")
        assertEquals(
            listOf("### Completed", "- reply to Ana", "", "### New Tasks", "- ship it", "", "### Priority Order", "1. Reply to Ana — quick win")
                .joinToString("\n"),
            P.moveProposalItem(text, "ship it", "completed", "new task", prepend = true),
        )
    }

    @Test
    fun untickingTheOnlyItemOfATrailingCompletedSectionAppendsNewTasks() {
        val unticked = P.moveProposalItem("Intro.\n\n### Completed\n- ship it\n", "ship it", "completed", "new task")
        assertEquals("Intro.\n\n### Completed\n\n### New Tasks\n- ship it\n", unticked)
        assertEquals("- ship it", P.parseOrientResponse(unticked).newTasks)
    }

    @Test
    fun tickingWithBothSectionsPresentAppendsToTheExistingCompletedList() {
        assertEquals(
            "### Completed\n- done one\n- todo two\n\n### New Tasks\n- todo one",
            P.moveProposalItem("### Completed\n- done one\n\n### New Tasks\n- todo one\n- todo two", "todo two", "new task", "completed"),
        )
    }

    @Test
    fun movingAnItemThatIsNotInTheSourceSectionLeavesContentUnchanged() {
        assertEquals(newTasksOnly, P.moveProposalItem(newTasksOnly, "not there", "new task", "completed"))
    }

    @Test
    fun todoAndPriorityItemParsing() {
        assertEquals(listOf("Call mum", "done", "plain"), P.parseTodoItems("- [ ] **Call** mum\n* [x] done\n\n- plain"))
        assertEquals(
            listOf(
                ProposalParser.PriorityItem("Reply to Ana", "quick win"),
                ProposalParser.PriorityItem("Garden", "weekend"),
                ProposalParser.PriorityItem("Czech", ""),
            ),
            P.parsePriorityItems("1. Reply to Ana — quick win\n2) Garden (weekend)\n- Czech"),
        )
    }
}
