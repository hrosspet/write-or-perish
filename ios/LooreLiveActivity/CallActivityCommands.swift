/// The extension's side of the call's shared intents (as VoiceActivityCommands
/// in this folder): their `perform` runs in the app, where the real
/// `CallActivityCommands` reaches the call; this one only lets the extension
/// compile them.
enum CallActivityCommands {
    static func run(_ command: CallActivityCommand) async {}
}
