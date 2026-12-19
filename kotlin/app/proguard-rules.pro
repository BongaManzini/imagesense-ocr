# R8 / ProGuard hardening for ImageSense-OCR Android
-keepattributes *Annotation*,Signature,InnerClasses,EnclosingMethod
-keep class com.imagesense.** { *; }
-dontwarn java.lang.invoke.StringConcatFactory
