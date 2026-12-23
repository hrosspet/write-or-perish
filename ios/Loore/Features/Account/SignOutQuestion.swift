import SwiftUI

/// The question before a sign-out deletes recorded audio that has not reached
/// Loore (#763). A sign-out button calls `AppState.requestSignOut(question:)`,
/// which signs out at once when this phone holds none of the account's, and
/// the screen carries `.signOutQuestion($question)`. "Show the choices": stay
/// signed in and the audio uploads, or sign out and it is deleted.
struct SignOutQuestion: Equatable {
    var title: String
    var message: String
    var confirm: String
    var cancel: String

    static let signOut = SignOutQuestion(
        title: "Sign out of Loore?",
        message: "Some audio you recorded hasn't reached Loore yet. Signing out deletes it from this phone. If you stay signed in, it uploads when you're back online.",
        confirm: "Sign out and delete it",
        cancel: "Stay signed in")

    /// Where the account could not be loaded ("can't reach Loore"): the
    /// sign-out deletes the unsent audio of every account on this phone.
    static let everyAccount = SignOutQuestion(
        title: "Sign out of Loore?",
        message: "This phone holds recorded audio that hasn't reached Loore yet. Signing out deletes all of it from this phone, for every account that recorded on it. If you stay signed in, your account's audio uploads once Loore can be reached.",
        confirm: "Sign out and delete it all",
        cancel: "Stay signed in")

    /// The More screen's Logout, in its words.
    static let logOut = SignOutQuestion(
        title: "Log out of Loore?",
        message: "Some audio you recorded hasn't reached Loore yet. Logging out deletes it from this phone. If you stay logged in, it uploads when you're back online.",
        confirm: "Log out and delete it",
        cancel: "Stay logged in")

    /// The More screen's Logout while a recording runs (#768): `AppState.signOut`
    /// stops it, and for a few seconds sends it and what waits of earlier ones.
    static let whileRecording = SignOutQuestion(
        title: "Log out of Loore?",
        message: "You are recording. Logging out stops the recording and sends what you have said to Loore, where you find it when you log in again. Anything that hasn't reached Loore after a few seconds is deleted from this phone, also from earlier recordings.",
        confirm: "Stop and log out",
        cancel: "Stay logged in")
}

extension View {
    /// The screen's sign-out question (#763), shown when `isPresented` is set
    /// by `AppState.requestSignOut(question:)`.
    func signOutQuestion(_ isPresented: Binding<Bool>, _ words: SignOutQuestion = .signOut) -> some View {
        modifier(SignOutQuestionModifier(isPresented: isPresented, words: words))
    }
}

private struct SignOutQuestionModifier: ViewModifier {
    @Environment(AppState.self) private var app
    @Binding var isPresented: Bool
    let words: SignOutQuestion

    func body(content: Content) -> some View {
        content.confirmationDialog(words.title, isPresented: $isPresented, titleVisibility: .visible) {
            Button(words.confirm, role: .destructive) { Task { await app.signOut() } }
                .accessibilityIdentifier("signOutQuestion.confirm")
            Button(words.cancel, role: .cancel) {}
        } message: {
            Text(words.message)
        }
    }
}
