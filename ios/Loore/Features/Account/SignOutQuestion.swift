import SwiftUI

/// What this phone holds of an account that Loore doesn't have yet: recorded audio (#763), text
/// written in a form (A.246).
enum UnsentHere {
    case audio, text, both
}

/// The question before a sign-out deletes recorded audio or text that has not
/// reached Loore (#763, A.246). A sign-out button calls
/// `AppState.requestSignOut(question:)`, which signs out at once when this phone
/// holds none of the account's, and the screen carries `.signOutQuestion($question)`.
/// "Show the choices": stay signed in and it is sent, or sign out and it is deleted.
struct SignOutQuestion: Equatable {
    var title: String
    var message: String
    var confirm: String
    var cancel: String

    static func signOut(_ held: UnsentHere) -> SignOutQuestion {
        SignOutQuestion(
            title: "Sign out of Loore?",
            message: "\(held.notThere) Signing out deletes it from this phone. If you stay signed in, \(held.isSent)",
            confirm: "Sign out and delete it",
            cancel: "Stay signed in")
    }

    /// Where the account could not be loaded ("can't reach Loore"): the
    /// sign-out deletes what this phone holds of every account.
    static func everyAccount(_ held: UnsentHere) -> SignOutQuestion {
        let (what, who, isSent): (String, String, String)
        switch held {
        case .audio: (what, who, isSent) = ("recorded audio that hasn't", "recorded on it", "your account's audio uploads")
        case .text: (what, who, isSent) = ("text that hasn't", "wrote on it", "your account's text is saved")
        case .both:
            (what, who, isSent) = ("text and recorded audio that haven't", "used it", "what is your account's is saved")
        }
        return SignOutQuestion(
            title: "Sign out of Loore?",
            message: "This phone holds \(what) reached Loore yet. Signing out deletes all of it from this phone, for every account that \(who). If you stay signed in, \(isSent) once Loore can be reached.",
            confirm: "Sign out and delete it all",
            cancel: "Stay signed in")
    }

    /// The More screen's Logout, in its words.
    static func logOut(_ held: UnsentHere) -> SignOutQuestion {
        SignOutQuestion(
            title: "Log out of Loore?",
            message: "\(held.notThere) Logging out deletes it from this phone. If you stay logged in, \(held.isSent)",
            confirm: "Log out and delete it",
            cancel: "Stay logged in")
    }

    /// The More screen's Logout while a recording runs (#768): `AppState.signOut`
    /// stops it, and for a few seconds sends it and what waits of earlier ones.
    static func whileRecording(_ held: UnsentHere) -> SignOutQuestion {
        SignOutQuestion(
            title: "Log out of Loore?",
            message: "You are recording. Logging out stops the recording and sends what you have said to Loore, where you find it when you log in again. Anything that hasn't reached Loore after a few seconds is deleted from this phone, also \(held == .audio ? "" : "text you wrote and what is left ")from earlier recordings.",
            confirm: "Stop and log out",
            cancel: "Stay logged in")
    }
}

private extension UnsentHere {
    var notThere: String {
        switch self {
        case .audio: return "Some audio you recorded hasn't reached Loore yet."
        case .text: return "Some text you wrote hasn't reached Loore yet."
        case .both: return "Some of your text and audio hasn't reached Loore yet."
        }
    }

    var isSent: String {
        self == .audio ? "it uploads when you're back online." : "it is saved when you're back online."
    }
}

extension View {
    /// The screen's sign-out question (#763), shown when `isPresented` is set
    /// by `AppState.requestSignOut(question:)`.
    func signOutQuestion(_ isPresented: Binding<Bool>,
                         _ words: @escaping (UnsentHere) -> SignOutQuestion = SignOutQuestion.signOut) -> some View {
        modifier(SignOutQuestionModifier(isPresented: isPresented, words: words))
    }
}

private struct SignOutQuestionModifier: ViewModifier {
    @Environment(AppState.self) private var app
    @Binding var isPresented: Bool
    let words: (UnsentHere) -> SignOutQuestion

    func body(content: Content) -> some View {
        let words = words(app.signOutAsksAbout)
        content.confirmationDialog(words.title, isPresented: $isPresented, titleVisibility: .visible) {
            Button(words.confirm, role: .destructive) { Task { await app.signOut() } }
                .accessibilityIdentifier("signOutQuestion.confirm")
            Button(words.cancel, role: .cancel) {}
        } message: {
            Text(words.message)
        }
    }
}
