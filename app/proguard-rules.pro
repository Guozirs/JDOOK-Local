# Keep the whole app package: Python (Chaquopy) calls WebEngine/Bridge methods by name,
# and the libxposed module entry is instantiated by the framework reflectively.
-keep class com.jdook.local.** { *; }

# Chaquopy runtime
-keep class com.chaquo.python.** { *; }
-dontwarn com.chaquo.python.**

# libxposed API 102
-keep class io.github.libxposed.** { *; }
-dontwarn io.github.libxposed.**

# JavaScript bridges
-keepclassmembers class * {
    @android.webkit.JavascriptInterface <methods>;
}

# Kotlin metadata / annotations used by Compose and kotlinx.serialization-free code paths
-keepattributes Signature,InnerClasses,EnclosingMethod,*Annotation*,AnnotationDefault
