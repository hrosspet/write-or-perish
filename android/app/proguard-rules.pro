# Release builds shrink with R8. The app uses no reflection-based serialization
# (JSON is read by hand from kotlinx.serialization's JsonElement), so no keep
# rules are needed yet.
