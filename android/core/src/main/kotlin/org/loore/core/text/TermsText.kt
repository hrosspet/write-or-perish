package org.loore.core.text

/**
 * The Terms & Conditions, version 2.0, copied verbatim from
 * `frontend/src/components/TermsModal.js`, as the iPhone has them
 * (`ios/Loore/Features/Onboarding/TermsText.swift`). Inline Markdown marks
 * what the web renders bold (`**…**`), italic (`*…*`) and as links.
 * `android/scripts/check_terms_text.py` compares this file's text with the
 * web component (CI runs it); every string literal in [TermsText.blocks] is
 * terms text, in reading order.
 */
sealed interface TermsBlock {
    data class Title(val text: String) : TermsBlock
    /** The TL;DR box: a bold heading and a numbered list. */
    data class SummaryBox(val title: String, val items: List<String>) : TermsBlock
    /** A quoted agreement in a box. */
    data class QuoteBox(val paragraphs: List<String>) : TermsBlock
    data class SectionTitle(val text: String) : TermsBlock
    data class Subheading(val text: String) : TermsBlock
    data class Paragraph(val text: String) : TermsBlock
    data class Bullets(val items: List<String>) : TermsBlock
    /** A list without bullets (the web's `listStyle: none`). */
    data class PlainList(val items: List<String>) : TermsBlock
    data class Table(val header: List<String>, val rows: List<List<String>>) : TermsBlock
    data object Rule : TermsBlock
    data class Footnote(val text: String) : TermsBlock
}

object TermsText {
    const val VERSION = "2.0"

    val blocks: List<TermsBlock> = listOf(
        TermsBlock.Title("Terms & Conditions"),
        TermsBlock.SummaryBox(title = "TL;DR — The 5 Things You Need to Know", items = listOf(
            "**This is alpha software.** Things will break. Data could be lost. No guarantees.",
            "**Your content is private by default.** Only you can see it, and AI cannot access it, unless you explicitly change the settings.",
            "**All content is encrypted at rest,** but developers can technically decrypt it (every such event is logged). This is a trust-based model, not a cryptographic guarantee.",
            "**If you enable AI chat,** your content is sent to third-party AI providers (OpenAI, Anthropic) for processing. If you enable AI training, that's **essentially irrevocable for already-trained models.** Also, for AI training, **don't submit content you don't have the rights for!**",
            "**You own your content.** We claim no rights to it except what's needed to run the service — and, if you opt in to training, a license to train our own models too.",
        )),
        TermsBlock.Rule,

        TermsBlock.SectionTitle("1. What Loore Is"),
        TermsBlock.Paragraph("Loore is a personal journaling app with optional AI features. It's currently in **alpha release** — meaning it is early, experimental software shared primarily among a small group of people."),
        TermsBlock.Paragraph("By using Loore, you agree to the terms below."),

        TermsBlock.SectionTitle("2. Alpha Disclaimer — Please Read This"),
        TermsBlock.Paragraph("**Loore is provided \"as is,\" with no warranties of any kind.**"),
        TermsBlock.Bullets(listOf(
            "The app **will** contain bugs. Features **will** change or disappear without notice.",
            "**Data loss is possible.** While we back up the server daily, we make no guarantee that your data will survive any particular incident — infrastructure failure, migration error, bug, or anything else.",
            "**There is no uptime guarantee.** The service may be unavailable at any time, for any duration, without notice.",
            "You can delete your account on the Account page. If you change your mind, you can still recover your account within 30 days by signing in; after that it is deleted forever, with everything in it. Copies in our backups are erased within another 30 days. Loore keeps a record of what your AI use cost, without your name.",
            "**No SLA, no support guarantees, no refunds.** This is alpha.",
        )),
        TermsBlock.Paragraph("By using Loore, you accept that you are doing so **entirely at your own risk.** The developers assume no responsibility for any data loss, damages, or other problems that may occur."),

        TermsBlock.SectionTitle("3. Your Content Is Yours"),
        TermsBlock.Paragraph("You retain full ownership of everything you create on Loore."),
        TermsBlock.Paragraph("We claim **no ownership and no license** over your content except for what is minimally necessary to operate the service: storing it, encrypting it, displaying it back to you, and processing it with AI if and only if you have opted into that."),
        TermsBlock.Paragraph("**One exception — AI training opt-in:** If you enable the \"AI training\" setting on specific content (see Section 6), you grant both the relevant AI providers **and Loore** a license to use that content for training machine learning models. More details in Section 6."),

        TermsBlock.SectionTitle("4. Privacy & How Your Data Is Handled"),
        TermsBlock.Subheading("What's Private by Default"),
        TermsBlock.Paragraph("When you create content on Loore, it is **private by default:**"),
        TermsBlock.Bullets(listOf(
            "**Visibility:** Only you can see it.",
            "**AI access:** No AI can read it.",
        )),
        TermsBlock.Paragraph("You control both of these settings per piece of content, and you can change them at any time."),
        TermsBlock.Subheading("Privacy Controls"),
        TermsBlock.Paragraph("**Who can see your content (visibility):**"),
        TermsBlock.PlainList(listOf(
            "Private (default) — Only you",
            "Circles — Shared with specific groups *(coming soon — not yet functional)*",
            "Public — Anyone can see it",
        )),
        TermsBlock.Paragraph("**How AI can use your content:**"),
        TermsBlock.PlainList(listOf(
            "None (default) — No AI access whatsoever",
            "Chat — AI can read this content to respond to you (not used for training — see Section 5)",
            "Train — AI providers and Loore may use this content for model training (see Section 6)",
        )),
        TermsBlock.Subheading("Encryption"),
        TermsBlock.Paragraph("All user content — text, audio files, transcripts, and profiles — is **encrypted at rest** using AES-256-GCM with encryption keys managed by Google Cloud KMS (envelope encryption)."),
        TermsBlock.Paragraph("**What this means in practice:**"),
        TermsBlock.Bullets(listOf(
            "Your data is encrypted on disk and in the database.",
            "It must be **decrypted server-side** whenever it needs to be processed — for displaying it to you, for AI interactions, or for search.",
            "The development team has server access and **can technically decrypt your data.** We commit to not doing so except for responding to legal requirements, or with your explicit permission. Every decryption event is logged and auditable.",
            "This is a **trust-based model.** We are being transparent about what we can and cannot guarantee, rather than making cryptographic promises we can't back up.",
        )),
        TermsBlock.Paragraph("**What is NOT encrypted:**"),
        TermsBlock.Bullets(listOf(
            "**Semantic embeddings** — abstract mathematical representations of your content — are stored unencrypted, isolated by your user ID. These enable search and AI features. They contain semantic information about your content but not the content itself.",
            "**Metadata** such as timestamps, content relationships, and privacy settings is not encrypted.",
        )),
        TermsBlock.Subheading("Who Else Touches Your Data"),
        TermsBlock.Paragraph("Loore uses the following third-party services that may process your data:"),
        TermsBlock.Table(header = listOf("Service", "What For"), rows = listOf(
            listOf("**Google Cloud Platform (GCP)**", "Server hosting and encryption key management (KMS)"),
            listOf("**OpenAI**", "AI chat, audio transcription, text-to-speech, and (if you opt in) model training"),
            listOf("**Anthropic**", "AI chat"),
            listOf("**Email provider (SMTP)**", "Sending login magic links"),
        )),
        TermsBlock.Paragraph("No other third-party services have access to your user content in the deployed application."),

        TermsBlock.SectionTitle("5. AI Chat Mode"),
        TermsBlock.Paragraph("When you set content to **\"Chat\"** AI usage:"),
        TermsBlock.Bullets(listOf(
            "That content may be sent to OpenAI or Anthropic's servers so the AI can read it and respond to you.",
            "Per these providers' API terms of service, content sent through the API is **not used for training** their models.",
            "We use separate API keys for chat vs. training to enforce this separation.",
            "If you later change the setting to \"None,\" future AI interactions will no longer include that content — but we cannot recall data already processed in past chat sessions.",
        )),

        TermsBlock.SectionTitle("6. AI Training Mode — Read This Carefully"),
        TermsBlock.Paragraph("When you set content to **\"Train\"** AI usage, you are making a significant choice:"),
        TermsBlock.Subheading("What Happens"),
        TermsBlock.Bullets(listOf(
            "Your content will be submitted to AI providers (currently OpenAI) for potential use in **training future AI models.**",
            "**Loore** may also use this content to train its own models in the future.",
            "In exchange, OpenAI provides free daily API credits that help keep Loore running.",
        )),
        TermsBlock.Subheading("What You Must Understand"),
        TermsBlock.Bullets(listOf(
            "**For models that have already been trained on your data, this is irrevocable.** You can withdraw consent going forward, and your data will not be included in future training runs — but it cannot be removed from models that have already learned from it.",
            "If you change the setting back to \"Chat\" or \"None,\" future training will stop, but past training cannot be undone.",
            "You **must have the legal rights** to any content you mark for training. If it's your original writing, you're fine. If it contains someone else's copyrighted work, song lyrics, or other material you don't have rights to — **do not enable training on it.** You bear full responsibility for this.",
        )),
        TermsBlock.Subheading("The License You Grant"),
        TermsBlock.Paragraph("By enabling \"Train\" on any content, you grant:"),
        TermsBlock.Bullets(listOf(
            "**To the relevant AI providers** (currently OpenAI): a license to use that content for development and improvement of their services, including model training, research, evaluation, and testing.",
            "**To Loore:** a license to use that content for training machine learning models, research, and development of the Loore service and related products.",
        )),
        TermsBlock.Paragraph("These licenses are:"),
        TermsBlock.Bullets(listOf(
            "**Non-exclusive** — you can do whatever else you want with your content.",
            "**Royalty-free** — no payment is owed by either party.",
            "**Revocable for future use** — you can turn off training and your content will not be included in future training runs.",
            "**Irrevocable for past training** — content already used to train a model cannot be extracted from that model.",
        )),
        TermsBlock.Subheading("OpenAI Content Sharing Agreement"),
        TermsBlock.Paragraph("By using Loore's AI training features, you also agree to OpenAI's Content Sharing Agreement:"),
        TermsBlock.QuoteBox(listOf(
            "This Content Sharing Agreement is between OpenAI, L.L.C. (\"us\" or \"we\") and you (\"Customer\"). This Content Sharing Agreement is incorporated into the terms located at openai.com unless the parties have negotiated a separate agreement for the Services, in which case such agreement will govern (the \"Business Terms\"). Capitalized terms not defined here are defined in the Business Terms or the Data Processing Agreement between the parties in connection with the Services (the \"DPA\"). This Content Sharing Agreement takes precedence in the event of any conflict.",
            "Notwithstanding anything set forth in the Business Terms, we may use Customer Content to develop and improve the Services, including for training our models and other research, development, evaluation, and testing purposes (\"Development Purposes\"). You expressly agree that use of Customer Data for the Development Purposes is not subject to the provisions of the DPA. OpenAI will process Customer Data for Development Purposes as an independent Data Controller. You are responsible for all Input provided by you and your End Users.",
            "You also represent and warrant that you have the rights, licenses, and permissions necessary – including as applicable that you have provided any notice to End Users, and collected any relevant consent from End Users (\"Notice\") – to provide the Input to the Services for the Development Purposes. You agree that you and your End Users will not provide any information as Input to the Services that you or your End Users do not want to be used for Development Purposes, such as sensitive, confidential, or proprietary information. You also agree that you will not use the Services to process (a) any data that includes or constitutes \"Protected Health Information,\" as defined under the HIPAA Privacy Rule (45 C.F.R. Section 160.103), or (b) any Personal Data of children under 13 or the applicable age of digital consent. You also agree that you will provide OpenAI a copy of your Notice upon OpenAI's request.",
        )),
        TermsBlock.Paragraph("The full agreement is incorporated into and governed by OpenAI's Business Terms at [openai.com](https://openai.com)."),

        TermsBlock.SectionTitle("7. What You Agree Not to Do"),
        TermsBlock.Bullets(listOf(
            "Do not submit **Protected Health Information** (as defined under HIPAA) or **personal data of children** under 13 or the applicable age of digital consent.",
            "Do not mark content for AI training unless you hold the necessary rights.",
            "Do not use Loore for any illegal purpose.",
            "Do not attempt to access other users' private content.",
        )),

        TermsBlock.SectionTitle("8. Liability"),
        TermsBlock.Paragraph("**To the maximum extent permitted by applicable law:**"),
        TermsBlock.Bullets(listOf(
            "Loore and its developers are not liable for any damages arising from your use of the service — including but not limited to data loss, service interruptions, security incidents, or any consequences of content being used for AI training.",
            "This is alpha software. See Section 2.",
        )),

        TermsBlock.SectionTitle("9. Changes to These Terms"),
        TermsBlock.Paragraph("We may update these terms as Loore evolves. When we make significant changes, we will notify you (through the app or by email) and ask you to re-accept. Continued use after notification constitutes acceptance."),

        TermsBlock.SectionTitle("10. Contact"),
        TermsBlock.Paragraph("For any questions, concerns, or account-related requests: [info@loore.org](mailto:info@loore.org)"),

        TermsBlock.Rule,
        TermsBlock.Footnote("*Terms Version: 2.0 — Last updated: February 9, 2026*"),
        TermsBlock.Paragraph("By clicking \"I Agree\", you confirm that you have read and understand these terms and that you consent to the terms described above."),
    )
}
