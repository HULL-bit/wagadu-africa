from __future__ import annotations

from rest_framework import serializers


class ConnectSerializer(serializers.Serializer):
    next = serializers.ChoiceField(choices=["outlook", "teams"], required=False, default="outlook")


class SendMailSerializer(serializers.Serializer):
    to = serializers.ListField(child=serializers.EmailField(), min_length=1, max_length=50)
    cc = serializers.ListField(child=serializers.EmailField(), max_length=50, required=False,
                               default=list)
    subject = serializers.CharField(max_length=255, allow_blank=True, default="")
    body = serializers.CharField(max_length=100_000, allow_blank=True, default="")


class ReplySerializer(serializers.Serializer):
    body = serializers.CharField(max_length=100_000)
    reply_all = serializers.BooleanField(required=False, default=False)


class MessageUpdateSerializer(serializers.Serializer):
    is_read = serializers.BooleanField()


class CalendarRangeSerializer(serializers.Serializer):
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()

    def validate(self, attrs):
        if attrs["end"] <= attrs["start"]:
            raise serializers.ValidationError("La fin doit suivre le début.")
        if (attrs["end"] - attrs["start"]).days > 62:
            raise serializers.ValidationError("Période maximale : 62 jours.")
        return attrs


class EventCreateSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=255)
    body = serializers.CharField(max_length=20_000, allow_blank=True, default="")
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    attendees = serializers.ListField(child=serializers.EmailField(), max_length=100,
                                      required=False, default=list)
    teams = serializers.BooleanField(required=False, default=True)

    def validate(self, attrs):
        if attrs["end"] <= attrs["start"]:
            raise serializers.ValidationError("La fin doit suivre le début.")
        return attrs
